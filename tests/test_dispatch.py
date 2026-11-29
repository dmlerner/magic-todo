"""todo-dispatch tests with a fake claude (a shell script) and no systemd: launch() runs the
runner in-process, so a poll does the whole dispatch synchronously."""

import datetime as dt
import json
import os
import stat
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest
import time_machine

from magictodo import brief, capture, chat, coordinator, dispatch, ops, readonly, runner
from magictodo.model import TodoError
from magictodo.store import Store

FAKE = r"""#!/usr/bin/env python3
# Fake claude: records its args, cwd and env, then streams stream-json events as $FAKE_MODE
# says ($FAKE_REPLY_MODE when called with --resume).
import json, os, subprocess, sys, time
log = os.environ["FAKE_LOG"]
resume = "--resume" in sys.argv
suffix = ".reply" if resume else ""
open(log + ".cwd" + suffix, "w").write(os.getcwd() + "\n")
open(log + ".args" + suffix, "w").write("\0".join(sys.argv[1:]))
open(log + ".env" + suffix, "w").write("\n".join(f"{k}={v}" for k, v in os.environ.items()))
mode = os.environ.get("FAKE_REPLY_MODE", "done") if resume else os.environ["FAKE_MODE"]
sid = sys.argv[sys.argv.index("--resume") + 1] if resume else "s1"
todo = os.environ.get("TODO_BIN")

def out(ev):
    print(json.dumps({**ev, "session_id": sid}), flush=True)

def text(t):
    out({"type": "assistant", "message": {"content": [{"type": "text", "text": t}]}})

def tool(i, name, inp, result, err=False):
    out({"type": "assistant", "message": {"content": [{"type": "tool_use", "id": i, "name": name, "input": inp}]}})
    out({"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": i,
         "content": result, "is_error": err}]}})

def finish(r, cost=0.01):
    # like claude, a resumed session reports its running total: 0.01 per process so far (MTD-k75sc1)
    seen = log + ".session." + sid
    n = (int(open(seen).read()) if os.path.exists(seen) else 0) + 1
    open(seen, "w").write(str(n))
    out({"type": "result", "subtype": "success", "is_error": False, "result": r,
         "total_cost_usd": round(cost * n, 6), "num_turns": 2, "duration_ms": 1000})

if mode == "nosession":       # claude --resume with a session it cannot load: no events at all
    print("No conversation found with session ID: " + sid, file=sys.stderr); sys.exit(1)
out({"type": "system", "subtype": "init", "cwd": os.getcwd()})
if mode == "crash":
    print("boom", file=sys.stderr); sys.exit(2)
if mode == "error":
    out({"type": "result", "subtype": "error_max_turns", "is_error": True, "result": ""}); sys.exit(1)
if mode == "think":           # thinking: one summarized block, one omitted (empty) block
    out({"type": "assistant", "message": {"content": [{"type": "thinking", "thinking": "", "signature": "x"},
         {"type": "thinking", "thinking": "Checking the task first\nthen the file.", "signature": "y"}]}})
    mode = "done"
if mode == "chatfile":         # a chat files a job (todo 94rw); the job itself just does it
    if os.environ.get("MAGICTODO_CHAT"):
        o = subprocess.run([todo, "add", "ZZ test job", "--assign", "claude", "--cwd", os.getcwd(), "--json"],
                           capture_output=True, text=True)
        open(log + ".filed", "w").write(o.stdout + o.stderr)
        mode = "chat"
    else:
        mode = "done"
if mode == "chatwake":         # a woken chat files the next round once, as any chat turn may
    if not os.path.exists(log + ".wakeadd"):
        o = subprocess.run([todo, "add", "ZZ round two", "--assign", "claude", "--cwd", os.getcwd()],
                           capture_output=True, text=True)
        open(log + ".wakeadd", "w").write(f"{o.returncode}\n{o.stderr}")
    mode = "chat"
text("Looking at the task.")
if mode == "done":
    text("Wrote the date into ok.txt\nIt says 2026-11-09.\nSTATUS: done")
if mode == "wait":            # pause mid-run until the test says go
    while not os.path.exists(log + ".go"):
        time.sleep(0.05)
tool("t1", "Write", {"file_path": os.path.join(os.getcwd(), "ok.txt"), "content": "x"}, "written")
open("ok.txt", "w").write("2026-11-09\n")
if mode == "subtasks":
    task = os.environ["FAKE_TASK"]
    ids = []
    for step in ("Step A", "Step B"):
        o = subprocess.run([todo, "add", step, "--parent", task], capture_output=True, text=True).stdout
        ids.append(o.split()[1])
        tool("t" + step[-1], "Bash", {"command": f"{todo} add '{step}' --parent {task}"}, o)
    subprocess.run([todo, "done", ids[0]], capture_output=True)
    mode = "needs"   # handed back, so the subtasks stay as Claude left them
if mode == "yours":
    task = os.environ["FAKE_TASK"]
    subprocess.run([todo, "edit", task, "--title", "Check the gutters", "--due", "2026-11-20"], capture_output=True)
    mode = "yoursend"
if mode == "quota":
    out({"type": "rate_limit_event", "rate_limit_info": {"status": "rejected", "resetsAt": int(os.environ.get("FAKE_RESET_AT") or time.time() + 86400)}})
    out({"type": "result", "subtype": "success", "is_error": True, "result": "You've hit your limit"}); sys.exit(1)
if mode == "refused":
    tool("r1", "Bash", {"command": "gmail send x"}, "REFUSED, NOT SENT: 4th mail to x.", err=True)
    tool("r2", "Bash", {"command": "curl -s http://127.0.0.1:1"},
         "Permission to use Bash with command curl -s http://127.0.0.1:1 has been denied.", err=True)
    tool("r3", "Bash", {"command": "for d in ${(s:,:)x}; do pb create $d; done"},
         "Claude Code can't be sure it read this command the way the shell will, so it can't rule out a dangerous removal. This requires explicit approval.", err=True)
    out({"type": "result", "subtype": "success", "is_error": False, "result": "Tried\nSTATUS: done",
         "permission_denials": [{"tool_name": "Bash", "tool_use_id": "r2", "tool_input": {"command": "curl -s http://127.0.0.1:1"}},
                                {"tool_name": "Bash", "tool_use_id": "r3", "tool_input": {"command": "for d in ${(s:,:)x}; do pb create $d; done"}}],
         "total_cost_usd": 0.01})
    sys.exit(0)
results = {
    "done": "Wrote the date into ok.txt\nIt says 2026-11-09.\nSTATUS: done",
    "needs": "Need the router password to continue\nSTATUS: needs-alex",
    "yoursend": "Filed it as your to-do, due Friday\nSTATUS: yours",
    "nostat": "Did something, maybe",
    "wait": "Waited, then wrote it\nSTATUS: done",
    "chat": "The answer is 42.\nMore detail here.",
    "chatstat": "Sure, done that.\nSTATUS: done",
    "needswrite": "Found it: the bug is on line 3 of a.txt\nSTATUS: needs-write fix line 3 of a.txt",
    "needsopus": "Looked: the race is subtle\nSTATUS: needs-opus the locking across two files",
}
if mode == "selfdone":
    subprocess.run([todo, "done", os.environ["FAKE_TASK"]], capture_output=True)
    finish("Did it and ticked it\nSTATUS: done")
else:
    finish(results[mode])
"""


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("MAGICTODO_DATA", str(tmp_path / "data"))
    monkeypatch.setenv("MAGICTODO_STATE", str(tmp_path / "state"))
    monkeypatch.setenv("MAGICTODO_DISPATCH_CONFIG", str(tmp_path / "dispatch.json"))
    monkeypatch.delenv("MAGICTODO_TODAY", raising=False)
    fake = tmp_path / "claude"
    fake.write_text(FAKE)   # system python3: a venv path with spaces cannot go in a #! line
    fake.chmod(fake.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setenv("MAGICTODO_CLAUDE", str(fake))
    monkeypatch.setenv("FAKE_LOG", str(tmp_path / "fake"))
    monkeypatch.setenv("FAKE_MODE", "done")
    monkeypatch.setenv("TODO_BIN", str(dispatch.TODO))
    notes = []
    pushes = []   # the tag/url/actions each push carried, parallel to notes

    def fake_notify(msg, title="", **extra):
        notes.append((title, msg))
        pushes.append(extra)
    monkeypatch.setattr(dispatch, "notify", fake_notify)
    launched = []

    def fake_launch(key, cwd, cfg, mode="_run"):
        launched.append(key if mode == "_run" else f"reply:{key}")
        hold = getattr(fake_launch, "hold", False)
        if not hold:
            (dispatch.run if mode == "_run" else dispatch.run_reply)(key)
        elif hold != "early" and mode == "_run":
            runner.mark_claude_started(Store(), key)   # held: as if claude runs; "early": dies before it
    monkeypatch.setattr(dispatch, "launch", fake_launch)
    monkeypatch.setattr(dispatch, "unit_active", lambda unit=None: False)

    class E:
        pass
    e = E()
    e.pushes = pushes
    e.tmp, e.notes, e.launched, e.launch, e.store = tmp_path, notes, launched, fake_launch, Store()
    e.mp = monkeypatch
    return e


def add(store, title, **kw):
    with store.transaction("test") as txn:
        return ops.add(txn, title, **kw)


def edit(store, tid, **kw):
    with store.transaction("test") as txn:
        return ops.edit(txn, tid, **kw)


def runs(e):
    return e.store.runs()


# --- selection ---------------------------------------------------------------

def test_selection(env):
    s = env.store
    a = add(s, "Claude job", assignee="claude")
    add(s, "Mine")                                                     # not assigned
    hid = add(s, "Hidden job", assignee="claude")
    edit(s, hid["id"], hide_until="2099-01-01")
    par = add(s, "Hidden parent")
    edit(s, par["id"], hide_until="2099-01-01")
    add(s, "Under hidden", assignee="claude", parent=par["id"])
    arch = add(s, "Archived job", assignee="claude")
    with s.transaction("test") as txn:
        ops.archive(txn, arch["id"])
    done = add(s, "Done job", assignee="claude")
    with s.transaction("test") as txn:
        ops.complete(txn, done["id"])

    assert [t["id"] for t in dispatch.candidates(s.read(), {}, dt.date.today(), 3)] == [a["id"]]
    dispatch.poll()
    assert env.launched == [f"{a['id']}@new"]
    dispatch.poll()                                   # the cycle is done: nothing reruns
    assert len(env.launched) == 1


def test_dry_run_changes_nothing(env):
    add(env.store, "Claude job", assignee="claude")
    dispatch.poll(dry_run=True)
    assert env.launched == []
    assert env.store.runs() == {}


# --- one at a time and the cap -------------------------------------------------

def test_one_at_a_time(env):
    cfgp = env.tmp / "dispatch.json"
    cfg = json.loads(cfgp.read_text()) if cfgp.exists() else {}
    cfgp.write_text(json.dumps({**cfg, "max_parallel": 1}))
    env.mp.setenv("MAGICTODO_DISPATCH_CONFIG", str(cfgp))
    env.launch.hold = True                            # the run "keeps going"
    add(env.store, "First", assignee="claude")
    add(env.store, "Second", assignee="claude")
    dispatch.poll()
    assert len(env.launched) == 1
    env.mp.setattr(dispatch, "unit_active", lambda unit=None: True)
    dispatch.poll()
    assert len(env.launched) == 1                     # still running: second waits
    assert list(runs(env).values())[0]["status"] == "running"

    env.launch.hold = False
    env.mp.setattr(dispatch, "unit_active", lambda unit=None: False)
    dispatch.run(env.launched[0])                     # first finishes
    dispatch.poll()
    assert len(env.launched) == 2
    assert {r["status"] for r in runs(env).values()} == {"done"}


def test_parallel_up_to_the_limit(env):
    """Default is 3 at once; a 4th waits; two tasks sharing a folder never run together."""
    env.launch.hold = True
    for n in ("A", "B", "C", "D"):
        add(env.store, n, assignee="claude")
    dispatch.poll()
    assert len(env.launched) == 3
    assert len({r["unit"] for r in runs(env).values()}) == 3
    env.mp.setattr(dispatch, "unit_active", lambda unit=None: True)
    dispatch.poll()
    assert len(env.launched) == 3                     # D waits for a free slot


def test_same_folder_waits(env):
    env.launch.hold = True
    shared = str(env.tmp / "shared")
    add(env.store, "One", assignee="claude", assignee_cwd=shared)
    add(env.store, "Two", assignee="claude", assignee_cwd=shared)
    dispatch.poll()
    assert len(env.launched) == 1
    going = runs(env)[env.launched[0]]
    other = [t for t in env.store.read().values() if t["id"] != going["task"]][0]
    why = dispatch.wait_reasons(env.store)
    assert set(why) == {other["id"]}
    assert why[other["id"]].startswith("Same folder as") and going["title"] in why[other["id"]]


def test_wait_reasons(env):
    """The app's Queued rows say why: a full set of slots, an archived parent."""
    cfgp = env.tmp / "dispatch.json"
    cfgp.write_text(json.dumps({"max_parallel": 1}))
    env.launch.hold = True
    jobs = [add(env.store, n, assignee="claude")["id"] for n in ("First", "Second")]
    par = add(env.store, "Shelved")
    under = add(env.store, "Under shelved", assignee="claude", parent=par["id"])
    with env.store.transaction("test") as txn:
        ops.archive(txn, par["id"])
    dispatch.poll()
    env.mp.setattr(dispatch, "unit_active", lambda unit=None: True)
    why = dispatch.wait_reasons(env.store)
    waiting = [j for j in jobs if f"{j}@new" not in env.launched]
    assert len(waiting) == 1 and why[waiting[0]].startswith("Session limit: 1 of 1")
    assert under["id"] not in why   # archived with its parent: not queued at all


def test_follow_up_under_a_done_task_runs_where_the_parent_ran(env):
    """A subtask assigned to Claude under a finished task is a follow-up: it runs (it used to sit
    "queued" forever), in the parent's folder, and its prompt points at the parent."""
    proj = env.tmp / "proj"
    par = add(env.store, "Research X", assignee="claude", assignee_cwd=str(proj))
    dispatch.poll()
    assert env.store.read()[par["id"]]["status"] == "done"
    sub = add(env.store, "Now put the costs in a table", assignee="claude", parent=par["id"])
    dispatch.poll()
    assert env.launched[-1] == f"{sub['id']}@new"
    r = runs(env)[f"{sub['id']}@new"]
    assert r["cwd"] == str(proj)
    prompt = dispatch.render_prompt(env.store.read(), sub["id"], proj, 1)
    assert f"Parent task: {par['id']}" in prompt
    assert brief.SHAPE in prompt   # the brief's parts are asked for (docs/design-skimmable-output.md)


def test_follow_up_uses_the_parents_scratch_folder(env):
    par = add(env.store, "Scratch research", assignee="claude")
    dispatch.poll()
    sub = add(env.store, "Follow-up", assignee="claude", parent=par["id"])
    dispatch.poll()
    assert runs(env)[f"{sub['id']}@new"]["cwd"] == str(dispatch.work_root() / par["id"])


def test_a_subtask_alex_adds_under_a_claude_task_goes_to_claude(env):
    """todo s66v: Alex's subtask under Claude's work is Claude's too; the steps a run adds are not."""
    job = add(env.store, "Look into the garage", assignee="claude")
    mine = add(env.store, "Clean toilets")
    assert add(env.store, "Also check the gate", parent=job["id"])["assignee"] == "claude"
    with env.store.transaction("claude") as txn:   # the run's progress bar
        step = ops.add(txn, "Read the logs", parent=job["id"])
    assert step["assignee"] is None
    assert add(env.store, "And the older logs", parent=step["id"])["assignee"] == "claude"
    assert add(env.store, "Buy the cleaner", parent=mine["id"])["assignee"] is None


def test_a_subtask_added_during_the_parents_run_runs_after_it(env):
    """It waits while the parent is queued or running (that run may do it), is left open when the
    parent finishes done, then runs in the parent's folder."""
    env.launch.hold = True
    proj = env.tmp / "proj"
    par = add(env.store, "Research X", assignee="claude", assignee_cwd=str(proj))
    dispatch.poll()
    assert env.launched == [f"{par['id']}@new"]
    env.mp.setattr(dispatch, "unit_active", lambda unit=None: True)
    sub = add(env.store, "Put the costs in a table", parent=par["id"])
    dispatch.poll()
    assert env.launched == [f"{par['id']}@new"]
    assert dispatch.wait_reasons(env.store)[sub["id"]].startswith("After “Research X”")
    dispatch.run(f"{par['id']}@new")   # the parent's run ends done without ticking the subtask
    tasks = env.store.read()
    assert tasks[par["id"]]["status"] == "done" and tasks[sub["id"]]["status"] == "open"
    env.mp.setattr(dispatch, "unit_active", lambda unit=None: False)
    env.launch.hold = False
    dispatch.poll()
    assert env.launched[-1] == f"{sub['id']}@new"
    assert runs(env)[f"{sub['id']}@new"]["cwd"] == str(proj)
    assert env.store.read()[sub["id"]]["status"] == "done"


def test_a_subtask_added_while_the_parent_waits_runs_after_it(env):
    """A queued parent (no slot yet) goes first, though the subtask's folder is free."""
    (env.tmp / "dispatch.json").write_text(json.dumps({"max_parallel": 1}))
    env.launch.hold = True
    busy = add(env.store, "Something else", assignee="claude")
    dispatch.poll()
    env.mp.setattr(dispatch, "unit_active", lambda unit=None: True)
    par = add(env.store, "Research Y", assignee="claude")
    sub = add(env.store, "Then summarise it", parent=par["id"])
    why = dispatch.wait_reasons(env.store)
    assert why[par["id"]].startswith("Session limit") and why[sub["id"]].startswith("After")
    dispatch.run(f"{busy['id']}@new")
    env.mp.setattr(dispatch, "unit_active", lambda unit=None: False)
    dispatch.poll()
    assert env.launched[-1] == f"{par['id']}@new"


def test_save_settings_validates(env):
    env.mp.setenv("MAGICTODO_DISPATCH_CONFIG", str(env.tmp / "settings.json"))
    assert dispatch.save_settings({"max_parallel": 5, "model": "sonnet"})["max_parallel"] == 5
    assert dispatch.config()["model"] == "sonnet"
    for bad in ({"max_parallel": 0}, {"max_parallel": "3"}, {"model": "gpt"}, {"permission_mode": "x"}):
        with pytest.raises(dispatch.TodoError):
            dispatch.save_settings(bad)


def test_interrupted_run_is_retried(env):
    env.launch.hold = True
    t = add(env.store, "Job", assignee="claude")
    dispatch.poll()                                   # starts, then the unit dies
    env.launch.hold = False
    dispatch.poll()                                   # sees it gone: interrupted, retries
    r = runs(env)[f"{t['id']}@new"]
    assert r["attempts"] == 2 and r["status"] == "done"
    assert "attempt 2" in (env.tmp / "state/dispatch/logs" / f"{t['id']}_new-2.prompt.md").read_text()


def test_no_daily_cap(env):
    for i in range(13):
        add(env.store, f"Job {i}", assignee="claude")
    for _ in range(14):
        dispatch.poll()
    assert len(env.launched) == 13


def test_the_weekly_reserve_holds_new_tasks_but_not_the_now_tag(env):
    from magictodo import quota
    env.mp.setattr(quota, "reserve_hold", lambda us=None: "the last 10% of the week is Alex's: test")
    add(env.store, "Slow", assignee="claude")
    urgent = add(env.store, "Urgent", assignee="claude", tags=["now"])
    for _ in range(3):
        dispatch.poll()
    assert len(env.launched) == 1 and env.launched[0].startswith(urgent["id"])
    env.mp.setattr(quota, "reserve_hold", lambda us=None: None)
    dispatch.poll()
    assert len(env.launched) == 2


# --- result handling ----------------------------------------------------------

def test_done_completes_and_records(env):
    t = add(env.store, "Write ok.txt", assignee="claude", notes="Use ISO dates.")
    dispatch.poll()
    got = env.store.read()[t["id"]]
    assert got["status"] == "done"
    assert got["assignee_result"].startswith("Wrote the date into ok.txt")
    assert "STATUS" not in got["assignee_result"]
    assert got["notes"].startswith("Use ISO dates.\n\n[")
    assert "Claude] Wrote the date" in got["notes"]
    assert env.notes == [("Claude did: Write ok.txt", "Wrote the date into ok.txt")]
    url = f"https://desktop.example.ts.net:8445/#/i/task/{t['id']}"
    assert env.pushes == [{"tag": f"magictodo-job-{t['id']}", "url": url, "actions": [
        {"action": f"MAGICTODO_REPLY_{t['id']}", "title": "Reply", "behavior": "textInput"},
        {"action": f"MAGICTODO_SEEN_{t['id']}", "title": "Read"},
        {"action": "URI", "title": "Open", "uri": url}]}]
    ev = env.store.events()[-1]
    assert ev["source"] == "claude" and ev["op"] == "done"
    # it ran in the default working dir, with the todo source set and no API key
    cwd = (env.tmp / "fake.cwd").read_text().strip()
    assert cwd == str(env.tmp / "state/work" / t["id"])
    e = (env.tmp / "fake.env").read_text()
    assert "MAGICTODO_SOURCE=claude" in e and "CLAUDE_CODE_PRINT_BG_WAIT_CEILING_MS=0" in e
    assert "ANTHROPIC_API_KEY" not in e
    args = (env.tmp / "fake.args").read_text().split("\0")
    assert "--model" not in args and "bypassPermissions" in args
    assert "Write ok.txt" in args[1] and "Use ISO dates." in args[1]


def test_repeating_task_rolls_forward_and_runs_next_cycle(env):
    t = add(env.store, "Weekly check", assignee="claude", repeat=ops.make_repeat("1w"))
    dispatch.poll()
    got = env.store.read()[t["id"]]
    assert got["status"] == "open" and got["completed"]
    assert got["due"] == (dt.date.today() + dt.timedelta(weeks=1)).isoformat()
    assert got["assignee"] == "claude"
    dispatch.poll()                                   # hidden until next week
    assert len(env.launched) == 1
    edit(env.store, t["id"], hide_until=None)         # pretend next week came
    dispatch.poll()
    assert len(env.launched) == 2 and env.launched[0] != env.launched[1]


def test_needs_alex_hands_back(env):
    env.mp.setenv("FAKE_MODE", "needs")
    t = add(env.store, "Fix router", assignee="claude", tags=["home"])
    dispatch.poll()
    got = env.store.read()[t["id"]]
    assert got["status"] == "open" and got["assignee"] is None
    assert got["tags"] == ["home", "needs-alex"]
    assert got["assignee_result"] == "Need the router password to continue"
    assert env.notes == [("Claude needs you: Fix router", "Need the router password to continue")]
    url = f"https://desktop.example.ts.net:8445/#/i/task/{t['id']}"
    assert env.pushes == [{"tag": f"magictodo-job-{t['id']}", "url": url, "actions": [
        {"action": f"MAGICTODO_REPLY_{t['id']}", "title": "Reply", "behavior": "textInput"},
        {"action": "URI", "title": "Open", "uri": url}]}]
    dispatch.poll()
    assert len(env.launched) == 1

    # Alex answers and assigns it to claude again: it runs once more, tag cleared
    env.mp.setenv("FAKE_MODE", "done")
    edit(env.store, t["id"], assignee="claude", notes=got["notes"] + "\nPassword is in 1Password.")
    dispatch.poll()
    assert len(env.launched) == 2
    got = env.store.read()[t["id"]]
    assert got["status"] == "done" and "needs-alex" not in got["tags"]


def test_missing_status_line_hands_back(env):
    env.mp.setenv("FAKE_MODE", "nostat")
    env.mp.setenv("FAKE_REPLY_MODE", "nostat")    # the one resume asking for it gets none either
    t = add(env.store, "Vague", assignee="claude")
    dispatch.poll()
    got = env.store.read()[t["id"]]
    assert got["assignee"] is None and "needs-alex" in got["tags"]
    assert "without a STATUS line" in got["assignee_result"]
    assert "--resume" in (env.tmp / "fake.args.reply").read_text()
    assert len(env.launched) == 1


def test_missing_status_line_is_asked_for_once(env):
    env.mp.setenv("FAKE_MODE", "nostat")
    env.mp.setenv("FAKE_REPLY_MODE", "done")
    t = add(env.store, "Vague", assignee="claude")
    dispatch.poll()
    got = env.store.read()[t["id"]]
    assert got["status"] == "done"                  # the resume gave the line
    args = (env.tmp / "fake.args.reply").read_text().split("\0")
    assert args[args.index("--resume") + 1] == "s1" and "status line" in args[1]
    r = env.store.runs()[f"{t['id']}@new"]
    assert r["status"] == "done" and r["result"].startswith("Did something, maybe")
    assert r["api_equiv_usd"] == pytest.approx(0.02)


def test_backoff_and_quota(env):
    from magictodo import runner
    now = dt.datetime(2026, 11, 10, 12, 0)
    t = {"id": "a", "assignee": "claude", "created": "1"}
    tasks = {"a": {**t}}
    ok = lambda *a, **k: True
    env.mp.setattr(dispatch, "is_runnable", ok)
    fin = lambda m: (now - dt.timedelta(minutes=m)).isoformat()
    for attempts, mins, runs_ in ((1, 16, True), (2, 30, False), (2, 61, True), (3, 61, False)):
        runs = {"a@new": {"task": "a", "status": "failed", "attempts": attempts, "finished": fin(mins)}}
        tasks["a"]["completed"] = None
        got = dispatch.candidates(tasks, runs, now.date(), 4, 15, now)
        assert bool(got) == runs_, (attempts, mins)
    assert runner.retry_delay_min(3, 15) == 240
    later = (now + dt.timedelta(hours=1)).astimezone().isoformat()
    runs = {"a@new": {"task": "a", "status": "blocked", "attempts": 3, "quota_until": later}}
    assert dispatch.candidates(tasks, runs, now.date(), 3, 15, now) == []
    assert dispatch.candidates(tasks, runs, now.date(), 3, 15, now + dt.timedelta(hours=2))   # no attempt used
    assert runner.quota_block(runs, now) == later and runner.quota_block(runs, now + dt.timedelta(hours=2)) is None


# Pinned clocks (MTD-lk1qs2): it failed at 23:48 when the fake's reset was a fixed 02:00 that had
# passed. The reset is now relative to the clock; these runs prove the time of day doesn't matter.
@pytest.mark.parametrize("clock", ["2026-11-11 23:50", "2026-11-12 00:05", "2026-11-12 01:59", "2026-11-12 13:00"])
def test_usage_limit_blocks_without_using_an_attempt(env, clock):
    with time_machine.travel(dt.datetime.fromisoformat(clock).astimezone(), tick=True):
        _usage_limit_blocks(env)


def _usage_limit_blocks(env):
    env.mp.setenv("FAKE_MODE", "quota")
    reset = int(time.time()) // 60 * 60 + 2 * 86400            # relative to the (pinned) clock, never a fixed date
    env.mp.setenv("FAKE_RESET_AT", str(reset))
    t = add(env.store, "Big job", assignee="claude")
    dispatch.poll()
    r = env.store.runs()[f"{t['id']}@new"]
    assert r["status"] == "blocked" and r["attempts"] == 1
    assert dt.datetime.fromisoformat(r["quota_until"]).timestamp() == reset
    got = env.store.read()[t["id"]]
    assert got["assignee"] == "claude" and env.notes == []      # nothing handed back, no push
    add(env.store, "Another", assignee="claude")
    dispatch.poll()
    assert len(env.launched) == 1                               # nothing starts until the reset
    runs = env.store.runs()
    with dispatch.state_lock(env.store) as box:                 # the reset passes
        box["state"]["runs"][f"{t['id']}@new"]["quota_until"] = "2026-01-01T00:00:00-08:00"
    env.mp.setenv("FAKE_MODE", "done")
    dispatch.poll()
    r = env.store.runs()[f"{t['id']}@new"]
    assert r["attempts"] == 1 and r.get("again")                # the same attempt, told to check first
    assert "earlier run" in prompt_of(env, t["id"])
    logs = env.tmp / "state/dispatch/logs"   # the blocked run's logs are kept beside the rerun's
    assert (logs / f"{t['id']}_new-1.prompt.md").exists() and (logs / f"{t['id']}_new-1~2.prompt.md").exists()


def test_refusals_are_stored_and_a_done_run_warned(env):
    env.mp.setenv("FAKE_MODE", "refused")
    t = add(env.store, "Send it", assignee="claude")
    dispatch.poll()
    r = env.store.runs()[f"{t['id']}@new"]
    assert r["status"] == "done" and r["refusal_count"] == 3 and "refused" in r["warning"]
    assert {x["tool"] for x in r["refusals"]} == {"Bash"}
    assert any(x["summary"].startswith("$ curl") for x in r["refusals"])
    # the detail is what the session was told, not a guess at the cause (todo 7xa9)
    assert any("can't be sure it read this command" in x["detail"] for x in r["refusals"])
    assert not any("deny rules" in x["detail"] for x in r["refusals"])
    err = [s for s in env.store.steps(t["id"]) if s["kind"] == "error"]
    assert len(err) == 1 and err[0]["summary"].startswith("3 refusals") and len(err[0]["data"]["refusals"]) == 3


@pytest.mark.parametrize("mode", ["crash", "error"])
def test_failures_retry_then_hand_back(env, mode):
    env.mp.setenv("FAKE_MODE", mode)
    (env.tmp / "dispatch.json").write_text(json.dumps({"retry_after_min": 0}))
    t = add(env.store, "Flaky", assignee="claude")
    dispatch.poll()
    assert env.store.read()[t["id"]]["assignee"] == "claude"     # one failure: not yet
    assert env.notes == []
    dispatch.poll()
    dispatch.poll()
    assert len(env.launched) == 3
    got = env.store.read()[t["id"]]
    assert got["assignee"] is None and "needs-alex" in got["tags"]
    assert "failed 3 times" in got["assignee_result"]
    assert env.notes[0][0] == "Claude needs you: Flaky"
    dispatch.poll()
    assert len(env.launched) == 3


def test_failed_run_waits_before_retry(env):
    env.mp.setenv("FAKE_MODE", "crash")
    add(env.store, "Flaky", assignee="claude")
    dispatch.poll()
    dispatch.poll()
    assert len(env.launched) == 1                     # 15 minutes haven't passed


def test_last_attempt_interrupted_hands_back(env):
    env.launch.hold = True
    t = add(env.store, "Dies", assignee="claude")
    for _ in range(4):
        dispatch.poll()
    assert len(env.launched) == 3
    got = env.store.read()[t["id"]]
    assert got["assignee"] is None and "Gave up after 3 attempts" in got["assignee_result"]


def test_task_completed_by_claude_itself_is_not_completed_twice(env):
    env.mp.setenv("FAKE_MODE", "selfdone")
    t = add(env.store, "Weekly self", assignee="claude", repeat=ops.make_repeat("1w"))
    env.mp.setenv("FAKE_TASK", t["id"])
    dispatch.poll()
    dones = [e for e in env.store.events() if e["op"] == "done"]
    assert len(dones) == 1


def test_model_tag_and_cwd(env, tmp_path):
    work = tmp_path / "proj"
    t = add(env.store, "Cheap job", assignee="claude", tags=["model:haiku"], assignee_cwd=str(work))
    dispatch.poll()
    args = (env.tmp / "fake.args").read_text().split("\0")
    assert args[args.index("--model") + 1] == "haiku"
    assert (env.tmp / "fake.cwd").read_text().strip() == str(work)
    assert env.store.read()[t["id"]]["status"] == "done"


def test_fable_and_effort_tags(env):
    t = add(env.store, "Plan job", assignee="claude", tags=["model:fable", "effort:high", "effort:nope"])
    dispatch.poll()
    args = (env.tmp / "fake.args").read_text().split("\0")
    assert args[args.index("--model") + 1] == "fable"
    assert args[args.index("--effort") + 1] == "high"
    assert env.store.read()[t["id"]]["status"] == "done"
    assert "--effort" not in dispatch.runner.claude_cmd("p", {"permission_mode": "x"}, None)
    assert "Hard planning goes to Fable" in prompt_of(env, t["id"])


def test_prompt_lists_subtasks(env):
    t = add(env.store, "Parent job", assignee="claude")
    add(env.store, "Step one", parent=t["id"], notes="careful")
    dispatch.poll()
    prompt = (env.tmp / "fake.args").read_text().split("\0")[1]
    assert "- [ ] Step one (id" in prompt and "careful" in prompt
    assert str(dispatch.TODO) in prompt


def test_parse_result():
    assert dispatch.parse_result("Did it\nmore\n\nSTATUS: done\n") == ("done", "Did it\nmore")
    assert dispatch.parse_result("Need X\n**STATUS: needs-alex**") == ("needs-alex", "Need X")
    assert dispatch.parse_result("STATUS: done\nthen more") == (None, "STATUS: done\nthen more")


def test_cli_wrapper_runs(env):
    out = subprocess.run([str(dispatch.PROJECT_ROOT / "bin/todo-dispatch"), "poll", "--dry-run"],
                         capture_output=True, text=True, env=os.environ)
    assert out.returncode == 0, out.stderr


# --- live steps, subtasks, replies (MTD-ajmybi) ---------------------------------------

def kinds(steps):
    return [s["kind"] for s in steps]


def test_thinking_summaries_are_asked_for_and_stored(env):
    env.mp.setenv("FAKE_MODE", "think")
    t = add(env.store, "Thoughtful job", assignee="claude")
    dispatch.poll()
    args = (env.tmp / "fake.args").read_text().split("\0")
    assert args[args.index("--thinking-display") + 1] == "summarized"
    th = [s for s in env.store.steps(task=t["id"]) if s["kind"] == "thinking"]
    assert len(th) == 1                               # the empty (omitted) block is not a step
    assert th[0]["summary"] == "Checking the task first"
    assert th[0]["data"]["text"] == "Checking the task first\nthen the file."
    assert env.store.read()[t["id"]]["status"] == "done"
    assert "--thinking-display" not in dispatch.runner.claude_cmd("p", {"permission_mode": "x", "thinking_display": None}, None)


def test_steps_are_stored_while_the_run_goes(env):
    env.mp.setenv("FAKE_MODE", "wait")
    t = add(env.store, "Slow job", assignee="claude", tags=["model:haiku"])
    th = threading.Thread(target=dispatch.poll)
    th.start()
    try:
        for _ in range(200):                          # the run is paused after its first text
            if "text" in kinds(env.store.steps(task=t["id"])):
                break
            time.sleep(0.05)
        mid = env.store.steps(task=t["id"])
        assert kinds(mid) == ["start", "text"]
        assert mid[0]["summary"] == "Started on haiku" and mid[1]["summary"] == "Looking at the task."
        assert env.store.runs()[f"{t['id']}@new"]["session_id"] == "s1"   # from the first event
        assert env.store.read()[t["id"]]["status"] == "open"
    finally:
        (env.tmp / "fake.go").write_text("")
        th.join(30)
    steps = env.store.steps(task=t["id"])
    assert kinds(steps) == ["start", "text", "tool", "result"]
    assert "final" not in steps[1]["data"]            # not the same words as the result
    tool = steps[2]
    assert tool["summary"].startswith("Write ") and tool["summary"].endswith("ok.txt")
    assert tool["data"]["ok"] is True and tool["data"]["output"] == "written"
    assert tool["rev"] > steps[1]["rev"]              # rewritten when the result came
    res = steps[3]
    assert res["summary"] == "Waited, then wrote it" and res["data"]["status"] == "done"
    assert res["data"]["cost_usd"] == 0.01
    assert all(s["run"] == f"{t['id']}@new" and s["turn"] == 0 for s in steps)
    assert env.store.read()[t["id"]]["status"] == "done"
    logs = env.tmp / "state/dispatch/logs"
    assert (logs / f"{t['id']}_new-1.jsonl").read_text().count("\n") >= 5


def test_prompt_asks_for_subtasks_and_claude_ticks_them(env):
    env.mp.setenv("FAKE_MODE", "subtasks")
    t = add(env.store, "Big job", assignee="claude")
    env.mp.setenv("FAKE_TASK", t["id"])
    dispatch.poll()
    prompt = (env.tmp / "fake.args").read_text().split("\0")[1]
    assert f'add "<step>" --parent {t["id"]}' in prompt and "done <subtask id>" in prompt
    assert "Deliver a working MVP and don't ask Alex" in prompt   # runner.DECIDE (todo 6e9b)
    assert "list --assigned claude" in prompt and "{todo}" not in prompt   # runner.QUEUE
    tasks = env.store.read()
    subs = sorted((c for c in tasks.values() if c["parent"] == t["id"]), key=lambda c: c["title"])
    assert [(c["title"], c["status"]) for c in subs] == [("Step A", "done"), ("Step B", "open")]
    bash = [s for s in env.store.steps(task=t["id"]) if s["kind"] == "tool" and s["summary"].startswith("$")]
    assert bash[0]["summary"] == f"$ todo add 'Step A' --parent {t['id']}"   # bin/todo path shortened
    assert tasks[t["id"]]["status"] == "open" and "needs-alex" in tasks[t["id"]]["tags"]


def test_reply_continues_the_session_and_finishes_the_task(env):
    env.mp.setenv("FAKE_MODE", "needs")
    t = add(env.store, "Fix router", assignee="claude")
    dispatch.poll()
    key = f"{t['id']}@new"
    assert env.store.read()[t["id"]]["assignee"] is None

    k, rep, step = dispatch.queue_reply(env.store, t["id"], "  It's hunter2  ")
    assert k == key and rep["status"] == "queued" and rep["text"] == "It's hunter2"
    assert step["kind"] == "message" and step["turn"] == 1 and step["data"]["from"] == "alex"
    assert (env.tmp / "state/todo.changed").exists() or env.store.changed_path.exists()
    env.notes.clear()
    dispatch.poll()
    assert env.launched == [key, f"reply:{key}"]
    args = (env.tmp / "fake.args.reply").read_text().split("\0")
    assert args[args.index("--resume") + 1] == "s1"
    assert "It's hunter2" in args[1] and "STATUS: needs-alex" in args[1]
    assert (env.tmp / "fake.cwd.reply").read_text().strip() == (env.tmp / "fake.cwd").read_text().strip()

    got = env.store.read()[t["id"]]
    assert got["status"] == "done" and "needs-alex" not in got["tags"]
    assert got["assignee_result"].startswith("Wrote the date")
    assert env.notes == [("Claude did: Fix router", "Wrote the date into ok.txt")]
    r = env.store.runs()[key]
    assert r["status"] == "done" and r["replies"][0]["status"] == "done" and "reply_running" not in r
    assert r["api_equiv_usd"] == pytest.approx(0.02)
    turn1 = [s for s in env.store.steps(task=t["id"]) if s["turn"] == 1]
    assert kinds(turn1) == ["message", "start", "text", "text", "tool", "result"]
    assert turn1[3]["data"]["final"] is True and "final" not in turn1[2]["data"]
    dispatch.poll()
    assert len(env.launched) == 2                     # nothing reruns


def test_follow_up_after_done_continues_the_session(env):
    t = add(env.store, "Write ok.txt", assignee="claude")
    dispatch.poll()
    key = f"{t['id']}@new"
    assert env.store.read()[t["id"]]["status"] == "done"
    dispatch.queue_reply(env.store, t["id"], "Why that date format?")
    env.notes.clear()
    dispatch.poll()
    assert env.launched == [key, f"reply:{key}"]
    args = (env.tmp / "fake.args.reply").read_text().split("\0")
    assert args[args.index("--resume") + 1] == "s1"
    assert "You finished this task" in args[1] and "Why that date format?" in args[1]
    assert "STATUS: done" in args[1]
    got = env.store.read()[t["id"]]
    assert got["status"] == "done"                    # still done, not completed twice
    assert [e["op"] for e in env.store.events() if e.get("task") == t["id"]].count("done") == 1
    assert env.notes == [("Claude did: Write ok.txt", "Wrote the date into ok.txt")]
    r = env.store.runs()[key]
    assert r["status"] == "done" and r["replies"][0]["status"] == "done"


def test_task_reply_names_the_files_sent_with_it(env):
    """todo qtam: a task's reply box takes files like a chat's. The reply prompt lists the files sent
    with the message under Alex's words, and other files attached since the run started apart."""
    from magictodo import attachments, runs
    t = add(env.store, "Write ok.txt", assignee="claude")
    dispatch.poll()
    pic, doc = env.tmp / "pic.jpg", env.tmp / "notes.txt"
    pic.write_bytes(b"jpeg")
    doc.write_text("notes")
    a = attachments.add_file(env.store, t["id"], pic)
    b = attachments.add_file(env.store, t["id"], doc)
    other = add(env.store, "ZZ test other")
    c = attachments.add_file(env.store, other["id"], pic)
    with pytest.raises(TodoError):
        runs.reply(env.store, "web", t["id"], "this?", [c["id"]])     # not this task's file
    runs.reply(env.store, "web", t["id"], "Look at this", [a["id"]])
    dispatch.poll()
    prompt = (env.tmp / "fake.args.reply").read_text().split("\0")[1]
    assert "Look at this\n\nHe attached these files" in prompt
    files_part, since_part = prompt.split("since you started: ")
    assert a["target"] in files_part and b["target"] in since_part and a["target"] not in since_part


def test_reply_with_a_quote_puts_the_passage_above_his_words(env):
    """docs/design-panes.md F10: a passage selected in the app goes with the message as its quote."""
    from magictodo import runs
    t = add(env.store, "Write ok.txt", assignee="claude")
    dispatch.poll()
    runs.reply(env.store, "web", t["id"], "Why this line?", quote="line one\nline two")
    dispatch.poll()
    prompt = (env.tmp / "fake.args.reply").read_text().split("\0")[1]
    assert "Alex quoted this passage:\n\n> line one\n> line two\n\nWhy this line?" in prompt


def test_reply_waits_for_the_run_and_for_a_slot(env):
    (env.tmp / "dispatch.json").write_text(json.dumps({"max_parallel": 1}))
    env.launch.hold = True
    t = add(env.store, "Job", assignee="claude")
    dispatch.poll()
    key = env.launched[0]
    with dispatch.state_lock(env.store) as box:       # the stream has started
        box["state"]["runs"][key]["session_id"] = "s1"
    dispatch.queue_reply(env.store, t["id"], "also do X")
    env.mp.setattr(dispatch, "unit_active", lambda unit=None: True)
    dispatch.poll()
    assert env.launched == [key]                      # the run is still going
    env.launch.hold = False
    env.mp.setattr(dispatch, "unit_active", lambda unit=None: False)
    dispatch.run(key)
    other = add(env.store, "Other", assignee="claude")
    env.launch.hold = True
    env.mp.setattr(dispatch, "unit_active", lambda unit=None: unit != dispatch.unit_name(key))
    with dispatch.state_lock(env.store) as box:       # a different job takes the only slot
        box["state"]["runs"][f"{other['id']}@new"] = {
            "task": other["id"], "title": "Other", "status": "running", "attempts": 1,
            "starts": [dt.datetime.now().isoformat(timespec="seconds")], "cwd": "/x", "unit": "u"}
    dispatch.poll()
    assert env.launched == [key]
    with dispatch.state_lock(env.store) as box:
        box["state"]["runs"][f"{other['id']}@new"]["status"] = "done"
    dispatch.poll()
    assert env.launched == [key, f"reply:{key}"]      # replies go before new jobs
    assert dispatch.launches_on(env.store.runs(), dt.date.today()) == 2   # Job + Other: the reply
                                                                          # doesn't count against the cap


def test_reply_waits_while_the_last_turn_wraps_up(env):
    """todo eet8: Claude's answer is recorded, but its unit lives on a minute or two (billing, State).
    A reply sent then waits for it instead of failing on "Unit ... already exists"."""
    env.mp.setenv("FAKE_MODE", "needs")
    t = add(env.store, "Chat", assignee="claude")
    dispatch.poll()
    key = env.launched[0]
    assert env.store.runs()[key]["status"] not in ("running", "finishing")
    dispatch.queue_reply(env.store, t["id"], "one more thing")
    env.mp.setattr(dispatch, "unit_active", lambda unit=None: unit == dispatch.unit_name(key))
    assert dispatch.poll() == 0
    assert env.launched == [key]                      # held, not failed
    r = env.store.runs()[key]
    assert r["replies"][0]["status"] == "queued" and "reply_running" not in r
    assert dispatch.wait_reasons(env.store)[t["id"]] == "Your reply · " + dispatch.WRAPPING_UP
    env.mp.setattr(dispatch, "unit_active", lambda unit=None: False)
    dispatch.poll()
    assert env.launched == [key, f"reply:{key}"]
    assert env.store.runs()[key]["replies"][0]["status"] == "done"


def test_reply_launch_into_a_live_unit_is_requeued(env):
    """The unit was gone when the poll looked and back (or still there) when systemd-run ran: the
    reply goes back in the queue, nothing is reported as failed, and a later poll starts it."""
    env.mp.setenv("FAKE_MODE", "needs")
    t = add(env.store, "Chat", assignee="claude")
    dispatch.poll()
    key = env.launched[0]
    before = env.store.runs()[key]["status"]
    dispatch.queue_reply(env.store, t["id"], "one more thing")
    live = {"now": False}
    real = env.launch

    def clash(k, cwd, cfg, mode="_run"):
        live["now"] = True
        raise subprocess.CalledProcessError(1, ["systemd-run"])
    env.mp.setattr(dispatch, "launch", clash)
    env.mp.setattr(dispatch, "unit_active", lambda unit=None: live["now"])
    env.notes.clear()
    assert dispatch.poll() == 0
    r = env.store.runs()[key]
    assert r["replies"][0]["status"] == "queued" and r["status"] == before and "reply_running" not in r
    assert "error" not in kinds(env.store.steps(task=t["id"]))[-1:]
    assert not env.notes
    env.mp.setattr(dispatch, "launch", real)
    live["now"] = False
    dispatch.poll()
    assert env.store.runs()[key]["replies"][0]["status"] == "done"


def test_reply_launch_failure_with_no_unit_fails_the_reply(env):
    env.mp.setenv("FAKE_MODE", "needs")
    t = add(env.store, "Chat", assignee="claude")
    dispatch.poll()
    key = env.launched[0]
    dispatch.queue_reply(env.store, t["id"], "one more thing")

    def broken(k, cwd, cfg, mode="_run"):
        raise subprocess.CalledProcessError(1, ["systemd-run"])
    env.mp.setattr(dispatch, "launch", broken)
    assert dispatch.poll() == 1
    r = env.store.runs()[key]
    assert r["replies"][0]["status"] == "failed" and "reply_running" not in r
    assert kinds(env.store.steps(task=t["id"]))[-1] == "error"


def test_failed_reply_puts_the_run_back(env):
    env.mp.setenv("FAKE_MODE", "needs")
    env.mp.setenv("FAKE_REPLY_MODE", "crash")
    t = add(env.store, "Fix router", assignee="claude")
    dispatch.poll()
    dispatch.queue_reply(env.store, t["id"], "try again")
    env.notes.clear()
    dispatch.poll()
    r = env.store.runs()[f"{t['id']}@new"]
    assert r["status"] == "handed_back" and r["replies"][0]["status"] == "failed"
    assert env.notes[0][0] == "Claude: Fix router"
    assert kinds(env.store.steps(task=t["id"]))[-1] == "error"
    got = env.store.read()[t["id"]]
    assert got["assignee"] is None and "needs-alex" in got["tags"]
    dispatch.poll()
    assert len(env.launched) == 2                     # neither the job nor the reply reruns


def test_interrupted_reply_is_not_a_job_retry(env):
    env.mp.setenv("FAKE_MODE", "needs")
    t = add(env.store, "Fix router", assignee="claude")
    dispatch.poll()
    dispatch.queue_reply(env.store, t["id"], "go on")
    env.launch.hold = True
    dispatch.poll()                                   # reply starts; its unit then dies
    assert env.store.runs()[f"{t['id']}@new"]["status"] == "running"
    dispatch.poll()                                   # requeued once (test_interrupted_reply_is_retried_once)
    dispatch.poll()                                   # dies again: final
    r = env.store.runs()[f"{t['id']}@new"]
    assert r["status"] == "handed_back" and r["replies"][0]["status"] == "failed"
    assert r["attempts"] == 1 and len(env.launched) == 3


def test_reply_needs_a_session(env):
    t = add(env.store, "Mine")
    with pytest.raises(dispatch.TodoError, match="no Claude session"):
        dispatch.queue_reply(env.store, t["id"], "hello")


def test_tool_summary():
    s = dispatch.tool_summary
    assert s("Bash", {"command": f"{dispatch.TODO} done ab12"}) == "$ todo done ab12"
    assert s("Bash", {"command": "a\nb"}) == "$ a ..."
    assert s("Bash", {"command": "T=x\n$T go", "description": "Go"}) == "$ T=x ...  (Go)"
    assert s("Bash", {"command": f'"{dispatch.TODO}" list'}) == "$ todo list"
    assert s("Read", {"file_path": str(dispatch.Path.home() / "x.md")}) == "Read ~/x.md"
    assert s("Grep", {"pattern": "foo", "path": "/tmp"}) == "Grep foo in /tmp"
    assert s("Agent", {"description": "look around"}) == "Agent: look around"
    assert s("Mystery", {"n": 1, "q": "why\nnot"}) == "Mystery: why"


# --- Stop (MTD-41j9fe) -------------------------------------------------------

def start_waiting_run(env, mode_var="FAKE_MODE", title="Long job"):
    """A run (or reply) whose fake claude waits for the .go file, going in a thread the way
    its unit would. Returns (task, key, thread)."""
    env.mp.setenv(mode_var, "wait")
    env.launch.hold = True
    t = add(env.store, title, assignee="claude")
    dispatch.poll()
    key = f"{t['id']}@new"
    th = threading.Thread(target=dispatch.run, args=(key,), daemon=True)
    th.start()
    wait_for_step(env, t["id"], "Looking at the task.")
    return t, key, th


def wait_for_step(env, tid, summary):
    for _ in range(200):
        if any(s["summary"] == summary for s in env.store.steps(task=tid)):
            return
        time.sleep(0.05)
    raise AssertionError(f"no step {summary!r}")


def fake_systemctl_stop(env, threads):
    """systemctl stop: the unit's processes end (here: the fake claude is let go and the runner
    thread finishes), and the call returns once they have."""
    stopped = []

    def stop_unit(unit):
        stopped.append(unit)
        (env.tmp / "fake.go").write_text("")
        for th in threads:
            th.join(10)
    env.mp.setattr(dispatch, "stop_unit", stop_unit)
    return stopped


def test_stop_a_running_job(env):
    t, key, th = start_waiting_run(env)
    units = fake_systemctl_stop(env, [th])
    env.notes.clear()
    assert dispatch.stop(env.store, t["id"]) == (key, "stopped")
    assert units == [f"todo-dispatch-run-{t['id']}"]
    r = env.store.runs()[key]
    assert r["status"] == "stopped" and r["stopped"] and r["finished"] and "stopping" not in r
    assert r["session_id"] == "s1"                    # kept: a reply continues the session
    assert not r.get("error") and not r.get("result")  # the runner wrote nothing: not failed, not done
    steps = env.store.steps(task=t["id"])
    assert steps[-1]["kind"] == "error" and steps[-1]["summary"] == "Stopped by you"
    assert steps[-1]["data"]["stopped"] is True
    assert not [s for s in steps if s["kind"] == "result" or s["summary"].startswith("Failed")]
    got = env.store.read()[t["id"]]
    assert got["status"] == "open" and got["assignee"] is None and "needs-alex" not in got["tags"]
    assert env.notes == []                            # Alex pressed it: no phone notification
    env.launch.hold = False
    dispatch.poll()
    assert env.launched == [key]                      # never retried
    # a reply continues the stopped session...
    env.mp.setenv("FAKE_REPLY_MODE", "needs")
    dispatch.queue_reply(env.store, t["id"], "only the first half, please")
    dispatch.poll()
    assert env.launched == [key, f"reply:{key}"]
    assert env.store.runs()[key]["status"] == "handed_back"
    # ...and giving it to Claude again starts a fresh run
    edit(env.store, t["id"], assignee="claude")
    env.mp.setenv("FAKE_MODE", "done")
    dispatch.poll()
    assert env.launched[-1] == key and env.store.runs()[key]["attempts"] == 1
    assert env.store.read()[t["id"]]["status"] == "done"


def test_stop_drops_queued_replies_but_a_later_reply_works(env):
    t, key, th = start_waiting_run(env)
    dispatch.queue_reply(env.store, t["id"], "also this")
    dispatch.queue_reply(env.store, t["id"], "and that")
    fake_systemctl_stop(env, [th])
    assert dispatch.stop(env.store, t["id"]) == (key, "stopped")
    r = env.store.runs()[key]
    assert [x["status"] for x in r["replies"]] == ["stopped", "stopped"]
    dropped = [s for s in env.store.steps(task=t["id"]) if s["summary"] == "Queued reply dropped by Stop"]
    assert len(dropped) == 2 and dropped[0]["data"]["reply"] == r["replies"][0]["id"]
    env.launch.hold = False
    env.mp.setenv("FAKE_REPLY_MODE", "needs")
    dispatch.poll()
    assert env.launched == [key]                      # the dropped replies never start
    dispatch.queue_reply(env.store, t["id"], "after stop")
    dispatch.poll()
    assert env.launched == [key, f"reply:{key}"]


def test_stop_a_reply_leaves_the_job_as_it_was(env):
    env.mp.setenv("FAKE_MODE", "needs")
    t = add(env.store, "Fix router", assignee="claude")
    dispatch.poll()
    key = f"{t['id']}@new"
    dispatch.queue_reply(env.store, t["id"], "try the other one")
    env.mp.setenv("FAKE_REPLY_MODE", "wait")
    env.launch.hold = True
    dispatch.poll()
    th = threading.Thread(target=dispatch.run_reply, args=(key,), daemon=True)
    th.start()
    wait_for_step(env, t["id"], "Continuing with your reply")
    fake_systemctl_stop(env, [th])
    assert dispatch.stop(env.store, t["id"]) == (key, "stopped")
    r = env.store.runs()[key]
    assert r["status"] == "handed_back" and r["replies"][0]["status"] == "stopped" and "reply_running" not in r
    last = env.store.steps(task=t["id"])[-1]
    assert last["summary"] == "Stopped by you" and last["turn"] == 1
    got = env.store.read()[t["id"]]
    assert "needs-alex" in got["tags"] and got["status"] == "open"


def test_stop_when_nothing_runs_or_it_just_finished(env):
    t = add(env.store, "Idle")
    with pytest.raises(dispatch.TodoError, match="nothing"):
        dispatch.stop(env.store, t["id"])
    t2, key, th = start_waiting_run(env, title="Quick")

    def finishes_first(unit):                         # it ended on its own as Stop came in
        with dispatch.state_lock(env.store) as box:
            box["state"]["runs"][key].pop("stopping")
        (env.tmp / "fake.go").write_text("")
        th.join(10)
    env.mp.setattr(dispatch, "stop_unit", finishes_first)
    assert dispatch.stop(env.store, t2["id"]) == (key, "finished")
    assert env.store.runs()[key]["status"] == "done"


def test_poll_does_not_call_a_run_being_stopped_interrupted(env):
    env.launch.hold = True
    t = add(env.store, "Job", assignee="claude")
    dispatch.poll()
    key = f"{t['id']}@new"
    with dispatch.state_lock(env.store) as box:
        box["state"]["runs"][key]["stopping"] = "2026-11-09T10:00:00"
    dispatch.poll()                                   # its unit is gone (unit_active False)
    assert env.store.runs()[key]["status"] == "running"


# --- routing: where a new task runs (route.py; tests/test_route.py has the router itself) ----

@pytest.fixture
def routed(env, tmp_path):
    """A life/ tree with one project, and a router answer the test sets: env.answer(...)."""
    from magictodo import route
    proj = tmp_path / "life/personal/magic-todo"
    (proj / ".pebble").mkdir(parents=True)
    (proj / "CLAUDE.md").write_text("# Magic to-do\n\nA personal to-do system.\n")
    calls = []

    def set_answer(text=None, error=None):
        def ask(prompt, model):
            calls.append((prompt, model))
            if error:
                raise RuntimeError(error)
            return {"text": text, "cost": 0.001}
        env.mp.setattr(route, "ask", ask)
    env.answer, env.route_calls, env.project = set_answer, calls, proj
    return env


def prompt_of(env, tid, attempt=1):
    """The newest prompt of that attempt (a rerun that used no attempt writes `<stem>~<n>`)."""
    logs = env.tmp / "state/dispatch/logs"
    reruns = sorted(logs.glob(f"{tid}_new-{attempt}~*.prompt.md"), key=lambda f: int(f.name.split("~")[1].split(".")[0]))
    return (reruns[-1] if reruns else logs / f"{tid}_new-{attempt}.prompt.md").read_text()


def routes(env):
    with dispatch.state_lock(env.store) as box:
        out = box["state"].get("routes") or {}
        box["state"] = None
    return out


def test_route_to_an_existing_project(routed):
    env = routed
    env.answer('{"decision": "existing", "folder": "personal/magic-todo", "reason": "the to-do app"}')
    t = add(env.store, "add a dark mode toggle to the magic todo app", assignee="claude")
    dispatch.poll()
    got = env.store.read()[t["id"]]
    assert got["assignee_cwd"] == str(env.project)
    assert got["title"] == "add a dark mode toggle to the magic todo app"      # never tidied
    assert "Runs in life/personal/magic-todo (picked by the dispatcher: the to-do app)" in got["notes"]
    assert (env.tmp / "fake.cwd").read_text().strip() == str(env.project)    # ran in the project
    assert "The dispatcher chose this folder for the task (life/personal/magic-todo: the to-do app)" \
        in prompt_of(env, t["id"])
    assert env.store.runs()[f"{t['id']}@new"]["route"]["decision"] == "existing"
    assert routes(env)[t["id"]]["decision"] == "existing" and len(env.route_calls) == 1
    assert "Title: add a dark mode toggle" in env.route_calls[0][0] and env.route_calls[0][1] == "haiku"


def test_route_none_keeps_the_scratch_folder_and_the_task_as_it_was(routed):
    env = routed
    env.answer('{"decision": "none", "reason": "errand"}')
    t = add(env.store, "buy a birthday present for mom", assignee="claude", notes="before the 20th")
    dispatch.poll()
    got = env.store.read()[t["id"]]
    assert got["assignee_cwd"] is None and got["title"] == "buy a birthday present for mom"
    assert got["notes"].startswith("before the 20th\n\n[")                      # only the run's result added
    assert "picked by the dispatcher" not in got["notes"]
    assert (env.tmp / "fake.cwd").read_text().strip() == str(dispatch.work_root() / t["id"])
    assert "dispatcher chose" not in prompt_of(env, t["id"]) and "route" not in env.store.runs()[f"{t['id']}@new"]
    assert routes(env)[t["id"]]["decision"] == "none"


def test_route_new_tells_the_run_to_start_a_project_once(routed):
    env = routed
    env.mp.setenv("FAKE_MODE", "needs")
    env.answer('{"decision": "new", "reason": "a new tool to build"}')
    t = add(env.store, "build a houseplant watering tracker", assignee="claude")
    dispatch.poll()
    got = env.store.read()[t["id"]]
    assert "No existing project fits this: a new tool to build" in got["notes"]
    assert got["assignee_cwd"] is None
    p = prompt_of(env, t["id"])
    assert "## This task starts a new project" in p and "start-project/SKILL.md" in p
    assert f"edit {t['id']} --cwd" in p and "Skip its step 6" in p
    assert "Plan it now, on Fable" in p and "Work the tickets" in p
    assert "--model fable" not in p and "the command Alex can paste" not in p
    assert (env.tmp / "fake.cwd").read_text().strip() == str(dispatch.work_root() / t["id"])
    # Alex gives it back to Claude: no second routing, and no second project
    edit(env.store, t["id"], assignee="claude")
    dispatch.poll()
    assert len(env.route_calls) == 1
    assert len(env.launched) == 2 and "starts a new project" not in prompt_of(env, t["id"])


def test_route_new_retry_keeps_the_instructions(routed):
    env = routed
    env.mp.setenv("FAKE_MODE", "crash")
    env.answer('{"decision": "new", "reason": "big"}')
    t = add(env.store, "set up a grocery price tracker", assignee="claude")
    dispatch.poll()
    with dispatch.state_lock(env.store) as box:     # the backoff is over
        box["state"]["runs"][f"{t['id']}@new"]["finished"] = "2000-01-01T00:00:00"
    env.mp.setenv("FAKE_MODE", "done")
    dispatch.poll()
    assert "starts a new project" in prompt_of(env, t["id"], 2)
    assert len(env.route_calls) == 1


def test_only_new_top_level_claude_tasks_without_a_folder_are_routed(routed):
    env = routed
    env.answer('{"decision": "none"}')
    add(env.store, "a chore")                                                    # not Claude's
    add(env.store, "has a folder", assignee="claude", assignee_cwd=str(env.tmp))
    par = add(env.store, "parent")
    add(env.store, "a subtask", assignee="claude", parent=par["id"])
    dispatch.poll()
    assert env.route_calls == [] and len(env.launched) == 2
    dispatch.poll(dry_run=True)
    assert env.route_calls == []


def test_a_routing_failure_never_holds_the_task_up(routed):
    env = routed
    env.answer(error="claude broke")
    t = add(env.store, "anything", assignee="claude")
    dispatch.poll()
    assert env.launched == [f"{t['id']}@new"]
    assert (env.tmp / "fake.cwd").read_text().strip() == str(dispatch.work_root() / t["id"])
    rec = routes(env)[t["id"]]
    assert rec["decision"] == "none" and "claude broke" in rec["error"]


def test_a_cleared_folder_stays_cleared(routed):
    """Routed once: Alex clearing the folder and giving it to Claude again means scratch."""
    env = routed
    env.mp.setenv("FAKE_MODE", "needs")
    env.answer('{"decision": "existing", "folder": "personal/magic-todo", "reason": "app"}')
    t = add(env.store, "dark mode", assignee="claude")
    dispatch.poll()
    edit(env.store, t["id"], assignee="claude", assignee_cwd=None)
    dispatch.poll()
    assert len(env.route_calls) == 1
    assert (env.tmp / "fake.cwd").read_text().strip() == str(dispatch.work_root() / t["id"])
    assert "dispatcher chose" not in prompt_of(env, t["id"])


def test_routing_can_be_switched_off(routed):
    env = routed
    env.answer('{"decision": "existing", "folder": "personal/magic-todo"}')
    (env.tmp / "dispatch.json").write_text(json.dumps({"route": False}))
    add(env.store, "dark mode", assignee="claude")
    dispatch.poll()
    assert env.route_calls == [] and len(env.launched) == 1


def test_a_task_changed_while_routing_is_left_alone(routed):
    env = routed
    t = add(env.store, "dark mode", assignee="claude")
    from magictodo import route

    def ask(prompt, model):          # Alex picks a folder himself while claude is deciding
        edit(env.store, t["id"], assignee_cwd=str(env.tmp))
        return {"text": '{"decision": "existing", "folder": "personal/magic-todo"}', "cost": 0}
    env.mp.setattr(route, "ask", ask)
    dispatch.poll()
    assert env.store.read()[t["id"]]["assignee_cwd"] == str(env.tmp)
    assert (env.tmp / "fake.cwd").read_text().strip() == str(env.tmp)


# --- watch captures (MTD-70x36f) ------------------------------------------------

def test_watch_capture_ending_yours_stays_alexs(env):
    env.mp.setenv("FAKE_MODE", "yours")
    t = capture.capture(env.store, "remind me to check the gutters on Friday", "watch", assignee="claude")
    env.mp.setenv("FAKE_TASK", t["id"])
    dispatch.poll()
    got = env.store.read()[t["id"]]
    assert got["status"] == "open" and got["assignee"] is None and got["tags"] == []
    assert got["title"] == "Check the gutters" and got["due"] == "2026-11-20"
    assert got["capture"]["text"] == "remind me to check the gutters on Friday"
    assert got["assignee_result"] == "Filed it as your to-do, due Friday"
    assert "Claude] Filed it" in got["notes"]
    (r,) = runs(env).values()
    assert r["status"] == "done" and r["outcome"] == "yours"
    assert env.notes == [("Filed for you: Check the gutters", "Filed it as your to-do, due Friday")]
    assert not any("needs you" in n[0] for n in env.notes)
    dispatch.poll()
    assert len(env.launched) == 1   # not picked up again


def test_only_watch_captures_get_the_watch_paragraph(env):
    w = capture.capture(env.store, "buy filters Friday", "watch", assignee="claude")
    a = capture.capture(env.store, "buy filters Friday", "web", assignee="claude")
    p = lambda tid: dispatch.render_prompt(env.store.read(), tid, env.tmp, 1)
    assert "dictated on Alex's watch" in p(w["id"]) and "STATUS: yours" in p(w["id"])
    assert "dictated on Alex" not in p(a["id"]) and "STATUS: yours" not in p(a["id"])


def test_high_priority_job_starts_before_an_older_normal_one(env):
    s = env.store
    old = add(s, "Older normal job", assignee="claude")
    low = add(s, "Someday job", assignee="claude", priority="low")
    hi = add(s, "Newer important job", assignee="claude", priority="high")
    order = [t["id"] for t in dispatch.candidates(s.read(), {}, dt.date.today(), 3)]
    assert order == [hi["id"], old["id"], low["id"]]


def test_a_hidden_claude_task_still_runs(env):
    """docs/design-panes.md: Hide never changes what Claude runs. The dispatcher reads store.read(), not refs.read()."""
    from magictodo import refs
    t = add(env.store, "Write ok.txt", assignee="claude")
    refs.set_state(env.store, f"task:{t['id']}", hidden=True)
    assert refs.read(env.store)[t["id"]]["hidden"] is True
    assert [x["id"] for x in dispatch.candidates(env.store.read(), {}, dt.date.today(), 3)] == [t["id"]]
    dispatch.poll()
    assert (env.tmp / "fake.args").exists()   # the fake claude was started for it
    assert refs.hidden_ids(env.store) == {t["id"]}   # and starting it did not unhide it


def test_runs_are_measured_and_compact_early(env):
    """todo v9wm: every session gets a metrics.db row, compacts at compact_window, and is told to stay lean."""
    from magictodo import metrics
    t = add(env.store, "Write ok.txt", assignee="claude")
    dispatch.poll()
    assert "CLAUDE_CODE_AUTO_COMPACT_WINDOW=200000" in (env.tmp / "fake.env").read_text()
    assert "Keep this session's own context small" in (env.tmp / "fake.args").read_text()
    rows = [dict(r) for r in metrics.connect().execute("SELECT * FROM claude_calls")]
    assert len(rows) == 1
    r = rows[0]
    assert (r["kind"], r["task"], r["key"], r["ok"], r["attempt"]) == ("run", t["id"], f"{t['id']}@new", 1, 1)
    assert r["project"] == f"scratch/{t['id']}" and r["log_stem"] == f"{t['id']}_new-1"
    assert r["compact_window"] == 200000 and r["prompt_chars"] > 100 and r["ended"] >= r["started"]


def test_compact_window_zero_leaves_it_to_claude(env):
    (env.tmp / "dispatch.json").write_text('{"compact_window": 0}')
    add(env.store, "Write ok.txt", assignee="claude")
    dispatch.poll()
    assert "CLAUDE_CODE_AUTO_COMPACT_WINDOW" not in (env.tmp / "fake.env").read_text()


# --- the coordinator's review of a done run (MTD-vxqobm) --------------------------------

SEND = {"verdict": "send_back", "reason": "no PDF", "message": "Make the PDF too"}
ALEX = {"verdict": "alex", "reason": "needs the router password"}
DECIDE_IT = {"verdict": "send_back", "reason": "asks only a preference", "message": "Pick ISO dates and finish"}


@pytest.fixture
def review(env):
    """coord_review on, and coordinator.ask answering the queued verdicts in turn (accept once
    none are left). env.prompts: (prompt, kwargs) of each call."""
    answers, prompts = [], []

    def ask(prompt, **kw):
        if kw.get("kind") == "coord-intake":   # sizing is tested below; here it changes nothing
            return {"text": '{"action": "run", "size": "normal", "reason": "x"}', "cost": 0}
        prompts.append((prompt, kw))
        a = answers.pop(0) if answers else {"verdict": "accept", "reason": "fine"}
        return {"text": json.dumps(a), "cost": 0.002}
    env.mp.setattr(coordinator, "ask", ask)

    def config(**kw):
        (env.tmp / "dispatch.json").write_text(json.dumps({"coord_review": "on", **kw}))
    config()
    env.answers, env.prompts, env.config = answers, prompts, config
    return env


def review_steps(e, tid):
    return [s for s in e.store.steps(task=tid) if "review" in s["data"]]


def test_review_accept_completes_as_today(review):
    t = add(review.store, "Write ok.txt", assignee="claude")
    dispatch.poll()
    key = f"{t['id']}@new"
    assert review.store.read()[t["id"]]["status"] == "done"
    assert review.notes == [("Claude did: Write ok.txt", "Wrote the date into ok.txt")]
    [(prompt, kw)] = review.prompts
    assert kw == {"kind": "coord-review", "model": "haiku", "effort": "low", "system": coordinator.REVIEW_SYSTEM,
                  "timeout": 90, "task": t["id"], "key": key, "cwd": str(review.tmp / "state/work" / t["id"])}
    assert "Title: Write ok.txt" in prompt and "Write 1" in prompt and "ok.txt" in prompt
    assert "Wrote the date into ok.txt" in prompt and "STATUS" not in prompt.split("final message")[1].split("## Your answer")[0]
    [rec] = review.store.runs()[key]["reviews"]
    assert rec["verdict"] == "accept" and rec["reason"] == "fine" and rec["shadow"] is False and rec["round"] == 1
    assert rec["model"] == "haiku" and rec["cost"] == 0.002 and rec["error"] is None and rec["at"]
    [st] = review_steps(review, t["id"])
    assert st["kind"] == "text" and st["summary"] == "Review: accepted. fine" and st["data"]["review"] == rec
    assert not (review.tmp / "fake.args.reply").exists()   # never resumed


def test_review_send_back_resumes_the_session_once(review):
    review.answers.append(SEND)
    t = add(review.store, "Write ok.txt", assignee="claude")
    dispatch.poll()
    key = f"{t['id']}@new"
    args = (review.tmp / "fake.args.reply").read_text().split("\0")
    assert args[args.index("--resume") + 1] == "s1"
    assert "Make the PDF too" in args[1] and "STATUS: done" in args[1] and "reviewer is wrong" in args[1]
    assert (dispatch.ddir() / "logs" / f"{t['id']}_new-1-review1.jsonl").exists()
    assert review.store.read()[t["id"]]["status"] == "done"   # the second done was accepted
    r = review.store.runs()[key]
    assert [x["verdict"] for x in r["reviews"]] == ["send_back", "accept"]
    assert [x["round"] for x in r["reviews"]] == [1, 2]
    assert "You sent the work back with: Make the PDF too" in review.prompts[1][0]
    assert r["api_equiv_usd"] == pytest.approx(0.02)            # both turns counted
    assert [s["summary"] for s in review_steps(review, t["id"])] == [
        "Review: sent back. Make the PDF too", "Review: accepted. fine"]
    starts = [s for s in review.store.steps(run=key) if s["kind"] == "start"]   # the send-back turn's own line (MTD-hw6kd1)
    assert [(s["summary"], s["data"].get("after_review")) for s in starts][-1] == ("Continuing after review", 1)
    assert len(starts) == 2
    last = review.store.last_steps()[key]                         # a review step is never the live line
    assert "review" not in last["data"]


def follow_ups(e, tid):
    return [x for x in e.store.read().values() if x["parent"] == tid and dispatch.FOLLOW_UP_TAG in x["tags"]]


def test_review_send_back_twice_is_a_follow_up_not_alex(review):
    """todo f4nq: past its send-backs the reviewer decides; the task completes with the caveat
    and what is missing becomes a Claude subtask, never a needs-alex with no question in it."""
    review.answers += [SEND, SEND]
    t = add(review.store, "Write ok.txt", assignee="claude")
    dispatch.poll()
    key = f"{t['id']}@new"
    got = review.store.read()[t["id"]]
    assert got["status"] == "done" and "needs-alex" not in got["tags"]
    [(title, msg)] = review.notes
    assert title == "Claude did: Write ok.txt" and not msg.startswith("Review")   # the first line is the work's
    [kid] = follow_ups(review, t["id"])
    assert kid["status"] == "open" and kid["assignee"] == "claude" and kid["title"] == "Follow-up: Make the PDF too"
    assert "Make the PDF too" in kid["notes"] and kid["assignee_cwd"] == review.store.runs()[key]["cwd"]   # its folder
    assert f"**Review:** Accepted with a caveat: no PDF. Follow-up {kid['id']} filed for Claude: Make the PDF too" \
        in got["assignee_result"]
    r = review.store.runs()[key]
    assert r["status"] == "done" and [x["verdict"] for x in r["reviews"]] == ["send_back", "follow_up"]
    assert r["reviews"][1]["follow_up"] == kid["id"]
    second = review.prompts[1][0]
    assert '"verdict": "follow_up"' in second and '"verdict": "send_back"' not in second
    assert '"verdict": "follow_up"' not in review.prompts[0][0]
    assert not (dispatch.ddir() / "logs" / f"{t['id']}_new-1-review2.jsonl").exists()   # one resume only
    assert [s["summary"] for s in review_steps(review, t["id"])][1] == \
        "Review: accepted with a follow-up. no PDF Still to do: Make the PDF too"


def test_review_follow_up_answer_files_its_title(review):
    review.config(coord_review_rounds=0)
    review.answers.append({"verdict": "follow_up", "reason": "chart missing", "title": "Add the chart",
                           "message": "Draw the cost chart from costs.csv"})
    t = add(review.store, "Write ok.txt", assignee="claude")
    dispatch.poll()
    assert review.store.read()[t["id"]]["status"] == "done"
    [kid] = follow_ups(review, t["id"])
    assert kid["title"] == "Follow-up: Add the chart" and "Draw the cost chart" in kid["notes"]
    assert not (review.tmp / "fake.args.reply").exists()


def test_review_of_a_follow_up_files_no_other(review):
    review.config(coord_review_rounds=0)
    review.answers.append(SEND)
    t = add(review.store, "Follow-up: x", assignee="claude", tags=[dispatch.FOLLOW_UP_TAG])
    dispatch.poll()
    got = review.store.read()[t["id"]]
    assert got["status"] == "done" and not follow_ups(review, t["id"])
    [rec] = review.store.runs()[f"{t['id']}@new"]["reviews"]
    assert rec["verdict"] == "accept" and "Still to do: Make the PDF too" in rec["reason"]
    assert "no follow_up of a follow-up" in review.prompts[0][0]


def test_review_alex_hands_back_with_the_result(review):
    review.answers.append({"verdict": "alex", "reason": "needs his bank login"})
    t = add(review.store, "Write ok.txt", assignee="claude")
    dispatch.poll()
    got = review.store.read()[t["id"]]
    assert got["status"] == "open" and got["assignee"] is None and "needs-alex" in got["tags"]
    assert review.notes == [("Claude needs you: Write ok.txt", "Review: needs his bank login")]
    assert "Wrote the date into ok.txt" in got["assignee_result"] and "Wrote the date into ok.txt" in got["notes"]
    assert not (review.tmp / "fake.args.reply").exists()
    assert [s["summary"] for s in review_steps(review, t["id"])] == ["Review: needs Alex. needs his bank login"]


@pytest.mark.parametrize("mode", ["crash", "nostat"])
def test_review_resumed_turn_that_fails_is_a_follow_up(review, mode):
    review.answers.append(SEND)
    review.mp.setenv("FAKE_REPLY_MODE", mode)
    t = add(review.store, "Write ok.txt", assignee="claude")
    dispatch.poll()
    got = review.store.read()[t["id"]]
    assert got["status"] == "done" and "needs-alex" not in got["tags"]
    assert got["assignee_result"].startswith("Wrote the date into ok.txt")   # the first result is kept
    assert "Accepted with a caveat: no PDF. It was sent back, but the resumed session" in got["assignee_result"]
    [kid] = follow_ups(review, t["id"])
    assert kid["title"] == "Follow-up: Make the PDF too" and kid["assignee"] == "claude"
    assert review.store.runs()[f"{t['id']}@new"]["status"] == "done"
    assert len(review.prompts) == 1


def test_review_shadow_records_but_completes(review):
    review.config(coord_review="shadow")
    review.answers.append(SEND)
    t = add(review.store, "Write ok.txt", assignee="claude")
    dispatch.poll()
    assert review.store.read()[t["id"]]["status"] == "done"
    assert not (review.tmp / "fake.args.reply").exists()
    [rec] = review.store.runs()[f"{t['id']}@new"]["reviews"]
    assert rec["verdict"] == "send_back" and rec["shadow"] is True
    assert [s["summary"] for s in review_steps(review, t["id"])] == ["Review (shadow): sent back. Make the PDF too"]


@pytest.mark.parametrize("how", ["coordinator", "off", "false", "noreview"])
def test_review_switched_off_makes_no_call(review, how):
    if how == "coordinator":
        review.config(coordinator=False)
    elif how in ("off", "false"):
        review.config(coord_review="off" if how == "off" else False)
    t = add(review.store, "Write ok.txt", assignee="claude", tags=["noreview"] if how == "noreview" else [])
    dispatch.poll()
    assert review.prompts == []
    assert review.store.read()[t["id"]]["status"] == "done"
    assert "reviews" not in review.store.runs()[f"{t['id']}@new"]


def test_review_only_when_the_settle_would_complete(review):
    """A reply on a handed-back task is reviewed; a follow-up on a finished one is not."""
    review.mp.setenv("FAKE_MODE", "needs")
    review.answers.append(ALEX)
    t = add(review.store, "Write ok.txt", assignee="claude")
    dispatch.poll()
    assert len(review.prompts) == 1                    # the hand-back is reviewed (MTD-eoblin): a real ask
    assert "needs-alex" in review.store.read()[t["id"]]["tags"]
    dispatch.queue_reply(review.store, t["id"], "the password is hunter2")
    dispatch.poll()
    assert len(review.prompts) == 2 and review.store.read()[t["id"]]["status"] == "done"
    dispatch.queue_reply(review.store, t["id"], "Why that date format?")
    dispatch.poll()
    assert len(review.prompts) == 2                    # the follow-up is not reviewed


# --- the review of a hand-back: needs-alex or no STATUS line (MTD-eoblin) ----------------------

def test_handback_with_a_real_ask_goes_to_alex_as_before(review):
    review.mp.setenv("FAKE_MODE", "needs")
    review.answers.append(ALEX)
    t = add(review.store, "Write ok.txt", assignee="claude")
    dispatch.poll()
    got = review.store.read()[t["id"]]
    assert got["status"] == "open" and got["assignee"] is None and "needs-alex" in got["tags"]
    assert review.notes == [("Claude needs you: Write ok.txt", "Need the router password to continue")]  # its own words
    [(prompt, kw)] = review.prompts
    assert kw["system"] == coordinator.HANDBACK_SYSTEM.format(ended="ended with STATUS: needs-alex")
    assert '"verdict": "send_back"' in prompt and '"verdict": "follow_up"' not in prompt
    assert "Need the router password to continue" in prompt
    [rec] = review.store.runs()[f"{t['id']}@new"]["reviews"]
    assert rec["verdict"] == "alex" and rec["handback"] is True
    assert [s["summary"] for s in review_steps(review, t["id"])] == [
        "Review of the hand-back: needs Alex. needs the router password"]
    assert not (review.tmp / "fake.args.reply").exists()


def test_handback_asking_nothing_is_sent_back_to_decide(review):
    review.mp.setenv("FAKE_MODE", "needs")
    review.answers.append(DECIDE_IT)
    t = add(review.store, "Write ok.txt", assignee="claude")
    dispatch.poll()
    args = (review.tmp / "fake.args.reply").read_text().split("\0")
    assert args[args.index("--resume") + 1] == "s1"
    assert "Pick ISO dates and finish" in args[1] and "You handed this task back to Alex" in args[1]
    got = review.store.read()[t["id"]]
    assert got["status"] == "done" and "needs-alex" not in got["tags"]
    assert review.notes == [("Claude did: Write ok.txt", "Wrote the date into ok.txt")]
    r = review.store.runs()[f"{t['id']}@new"]
    assert [(x["verdict"], x["handback"]) for x in r["reviews"]] == [("send_back", True), ("accept", False)]
    assert review.prompts[1][1]["system"] == coordinator.REVIEW_SYSTEM   # its done is reviewed as usual


def test_handback_twice_settles_done_with_a_follow_up(review):
    review.mp.setenv("FAKE_MODE", "needs")
    review.mp.setenv("FAKE_REPLY_MODE", "needs")
    review.answers += [DECIDE_IT, DECIDE_IT]
    t = add(review.store, "Write ok.txt", assignee="claude")
    dispatch.poll()
    got = review.store.read()[t["id"]]
    assert got["status"] == "done" and "needs-alex" not in got["tags"]
    [kid] = follow_ups(review, t["id"])
    assert kid["assignee"] == "claude" and kid["title"] == "Follow-up: Pick ISO dates and finish"
    assert "**Review:** Accepted with a caveat: asks only a preference." in got["assignee_result"]
    second = review.prompts[1][0]
    assert '"verdict": "follow_up"' in second and '"verdict": "send_back"' not in second
    assert "You sent the work back with: Pick ISO dates" in second
    assert [x["verdict"] for x in review.store.runs()[f"{t['id']}@new"]["reviews"]] == ["send_back", "follow_up"]


def test_handback_accept_settles_done(review):
    review.mp.setenv("FAKE_MODE", "needs")
    review.answers.append({"verdict": "accept", "reason": "the report is written; reading it is his"})
    t = add(review.store, "Write ok.txt", assignee="claude")
    dispatch.poll()
    got = review.store.read()[t["id"]]
    assert got["status"] == "done" and "needs-alex" not in got["tags"]
    assert got["assignee_result"].startswith("Need the router password to continue")
    assert "**Review:** Settled done: the report is written; reading it is his." in got["assignee_result"]
    assert not (review.tmp / "fake.args.reply").exists()


def test_no_status_line_is_reviewed_too(review):
    review.mp.setenv("FAKE_MODE", "nostat")
    review.mp.setenv("FAKE_REPLY_MODE", "nostat")   # the one status resume gives none either
    review.answers.append(ALEX)
    t = add(review.store, "Write ok.txt", assignee="claude")
    dispatch.poll()
    got = review.store.read()[t["id"]]
    assert "needs-alex" in got["tags"] and "ended without a STATUS line, even when asked" in got["assignee_result"]
    [(prompt, kw)] = review.prompts
    assert kw["system"] == coordinator.HANDBACK_SYSTEM.format(ended=coordinator.HANDBACK_ENDED[None])


def test_no_status_line_sent_back_and_still_none_is_a_follow_up(review):
    review.mp.setenv("FAKE_MODE", "nostat")
    review.mp.setenv("FAKE_REPLY_MODE", "nostat")
    review.answers.append(DECIDE_IT)
    t = add(review.store, "Write ok.txt", assignee="claude")
    dispatch.poll()
    got = review.store.read()[t["id"]]
    assert got["status"] == "done" and "needs-alex" not in got["tags"]
    assert "It was sent back, but the resumed session ended without a STATUS line." in got["assignee_result"]
    assert len(follow_ups(review, t["id"])) == 1 and len(review.prompts) == 1


@pytest.mark.parametrize("how", ["fails", "off", "shadow"])
def test_handback_review_never_loses_the_hand_back(review, how):
    review.mp.setenv("FAKE_MODE", "needs")
    review.answers.append(DECIDE_IT)
    if how == "fails":
        review.mp.setattr(coordinator, "ask", lambda prompt, **kw: (_ for _ in ()).throw(RuntimeError("timeout")))
    elif how == "off":
        review.config(coord_handback=False)
    else:
        review.config(coord_review="shadow")
    t = add(review.store, "Write ok.txt", assignee="claude")
    dispatch.poll()
    got = review.store.read()[t["id"]]
    assert got["status"] == "open" and "needs-alex" in got["tags"]
    assert not (review.tmp / "fake.args.reply").exists()
    recs = review.store.runs()[f"{t['id']}@new"].get("reviews")
    if how == "fails":
        [rec] = recs
        assert rec["verdict"] == "alex" and "timeout" in rec["error"]
    elif how == "off":
        assert recs is None and review.prompts == []
    else:
        assert [x["verdict"] for x in recs] == ["send_back"] and recs[0]["shadow"] is True


def test_stop_during_the_send_back_turn(review):
    review.answers.append(SEND)
    review.mp.setenv("FAKE_REPLY_MODE", "wait")
    review.launch.hold = True
    t = add(review.store, "Long job", assignee="claude")
    dispatch.poll()
    key = f"{t['id']}@new"
    th = threading.Thread(target=dispatch.run, args=(key,), daemon=True)
    th.start()
    for _ in range(200):
        if (review.tmp / "fake.args.reply").exists():
            break
        time.sleep(0.05)
    else:
        raise AssertionError("never resumed")
    fake_systemctl_stop(review, [th])
    assert dispatch.stop(review.store, t["id"]) == (key, "stopped")
    r = review.store.runs()[key]
    assert r["status"] == "stopped" and not r.get("result") and not r.get("error")
    got = review.store.read()[t["id"]]
    assert got["status"] == "open" and got["assignee"] is None
    assert not [s for s in review.store.steps(task=t["id"]) if s["kind"] == "result"]


# --- the coordinator's intake: sizing a new Claude task (MTD-oex446) -------------------------

@pytest.fixture
def intake(env):
    """coordinator.ask answering the queued intake answers in turn (run/normal once none are left).
    env.prompts: kwargs of each call; env.config(**kw) writes dispatch.json."""
    answers, prompts = [], []

    def ask(prompt, **kw):
        prompts.append({**kw, "prompt": prompt})
        a = answers.pop(0) if answers else {"action": "run", "size": "normal", "reason": "ok"}
        if isinstance(a, Exception):
            raise a
        return {"text": json.dumps(a), "cost": 0.001}
    env.mp.setattr(coordinator, "ask", ask)
    env.answers, env.prompts = answers, prompts
    env.config = lambda **kw: (env.tmp / "dispatch.json").write_text(json.dumps({"coord_intake": "size", **kw}))
    env.config()
    return env


TRIVIAL = {"action": "run", "size": "trivial", "reason": "one lookup"}


def test_intake_trivial_tags_and_runs_on_sonnet_low(intake):
    intake.answers.append(TRIVIAL)
    t = add(intake.store, "What time is it in Tokyo", assignee="claude")
    dispatch.poll()
    got = intake.store.read()[t["id"]]
    assert {"model:sonnet", "effort:low"} <= set(got["tags"])
    assert "Sized as small: runs on sonnet at low effort (one lookup)" in got["notes"]
    assert "Remove the model:/effort: tags" in got["notes"]
    args = (intake.tmp / "fake.args").read_text().split("\0")
    assert args[args.index("--model") + 1] == "sonnet" and args[args.index("--effort") + 1] == "low"
    [kw] = intake.prompts
    assert kw["kind"] == "coord-intake" and kw["task"] == t["id"] and kw["model"] == "haiku"
    with dispatch.state_lock(intake.store) as box:
        rec = box["state"]["intake"][t["id"]]
    assert rec["size"] == "trivial" and rec["applied"] is True and rec["cost"] == 0.001 and rec["error"] is None


def test_intake_normal_leaves_the_task_alone(intake):
    t = add(intake.store, "Build a thing", assignee="claude")
    dispatch.poll()
    got = intake.store.read()[t["id"]]
    assert got["tags"] == [] and "Sized" not in got["notes"]
    args = (intake.tmp / "fake.args").read_text().split("\0")
    assert "--model" not in args
    assert len(intake.prompts) == 1


# --- Sonnet or Opus per task (todo 6fn9, taskmodel.py) ------------------------------------------

ROUTINE = {"action": "run", "size": "routine", "reason": "a known lookup"}
HARD = {"action": "run", "size": "hard", "reason": "design across files"}


def fake_args(e, reply=False):
    return (e.tmp / ("fake.args.reply" if reply else "fake.args")).read_text().split("\0")


def model_arg(args):
    return args[args.index("--model") + 1] if "--model" in args else None


def test_intake_routine_runs_on_sonnet_with_its_reason(intake):
    from magictodo import metrics
    intake.answers.append(ROUTINE)
    t = add(intake.store, "Summarise the logs", assignee="claude")
    dispatch.poll()
    got = intake.store.read()[t["id"]]
    assert "model:sonnet" in got["tags"] and "effort:low" not in got["tags"]
    assert "Sized as routine: runs on sonnet (a known lookup)" in got["notes"]
    args = fake_args(intake)
    assert model_arg(args) == "sonnet" and "--effort" not in args
    assert "STATUS: needs-opus" in args[1]                        # it may ask for Opus
    r = runs(intake)[f"{t['id']}@new"]
    assert r["model_pick"] == {"model": "sonnet", "by": "intake", "why": "picked at intake: a known lookup"}
    start = [s for s in intake.store.steps(task=t["id"]) if s["kind"] == "start"][0]
    assert start["summary"] == "Started on sonnet (picked at intake: a known lookup)"
    [row] = [dict(x) for x in metrics.connect().execute("SELECT * FROM claude_calls WHERE task = ?", (t["id"],))]
    assert row["model"] == "sonnet"
    assert json.loads(row["extra"])["model_by"] == "intake"
    assert intake_rec(intake, t["id"])["tags"] == ["model:sonnet"]


def test_intake_routine_under_task_model_default_keeps_the_default(intake):
    intake.config(task_model="default")
    intake.answers.append(ROUTINE)
    t = add(intake.store, "Summarise the logs", assignee="claude")
    dispatch.poll()
    assert intake.store.read()[t["id"]]["tags"] == []
    assert model_arg(fake_args(intake)) is None


def test_intake_hard_runs_on_the_default_and_says_why(intake):
    intake.answers.append(HARD)
    t = add(intake.store, "Redesign sync", assignee="claude")
    dispatch.poll()
    assert intake.store.read()[t["id"]]["tags"] == []
    args = fake_args(intake)
    assert model_arg(args) is None and "needs-opus" not in args[1]
    start = [s for s in intake.store.steps(task=t["id"]) if s["kind"] == "start"][0]
    assert start["summary"] == "Started (judged hard at intake: design across files)"


def test_failed_sonnet_run_retries_on_opus(intake):
    intake.config(retry_after_min=0)
    intake.mp.setenv("FAKE_MODE", "crash")
    intake.answers.append(ROUTINE)
    t = add(intake.store, "Summarise the logs", assignee="claude")
    dispatch.poll()
    assert model_arg(fake_args(intake)) == "sonnet"
    intake.mp.setenv("FAKE_MODE", "done")
    dispatch.poll()
    assert model_arg(fake_args(intake)) == "opus"
    r = runs(intake)[f"{t['id']}@new"]
    assert r["status"] == "done" and r["attempts"] == 2
    assert r["model_pick"]["by"] == "escalated" and "failed run" in r["model_pick"]["why"]


def test_alexs_own_sonnet_tag_is_not_escalated(env):
    (env.tmp / "dispatch.json").write_text(json.dumps({"retry_after_min": 0}))
    env.mp.setenv("FAKE_MODE", "crash")
    add(env.store, "Flaky", assignee="claude", tags=["model:sonnet"])
    dispatch.poll()
    env.mp.setenv("FAKE_MODE", "done")
    dispatch.poll()
    assert model_arg(fake_args(env)) == "sonnet"


def test_needs_opus_resumes_the_session_on_opus_using_no_attempt(intake):
    intake.mp.setattr(runner, "transcript_exists", lambda sid: sid == "s1")
    intake.mp.setenv("FAKE_MODE", "needsopus")
    intake.answers.append(ROUTINE)
    t = add(intake.store, "Fix the race", assignee="claude")
    key = f"{t['id']}@new"
    dispatch.poll()
    r = runs(intake)[key]
    assert r["status"] == "interrupted" and r["opus_needed"] and "locking across two files" in r["opus_what"]
    assert intake.store.read()[t["id"]]["assignee"] == "claude"     # not handed back
    assert any("asked for Opus" in s["summary"] for s in intake.store.steps(task=t["id"]))
    dispatch.poll()
    args = fake_args(intake, reply=True)                               # the resumed session
    assert model_arg(args) == "opus" and args[args.index("--resume") + 1] == "s1"
    assert "continues on Opus" in args[1]
    r = runs(intake)[key]
    assert r["status"] == "done" and r["attempts"] == 1 and r["model_pick"]["by"] == "escalated"


def test_needs_opus_from_an_opus_run_is_handed_back(env):
    env.mp.setenv("FAKE_MODE", "needsopus")
    t = add(env.store, "Fix the race", assignee="claude", tags=["model:opus"])
    dispatch.poll()
    assert env.store.read()[t["id"]]["assignee"] is None


def test_chat_runs_on_sonnet_and_may_tag_itself_opus(env):
    env.mp.setenv("FAKE_MODE", "chat")
    t = make_chat(env)
    dispatch.poll()
    args = fake_args(env)
    assert model_arg(args) == "sonnet" and f"edit {t['id']} --tag model:opus" in args[1]
    edit(env.store, t["id"], tags=["model:opus"])            # the chat escalated itself (or Alex picked Opus)
    dispatch.queue_reply(env.store, t["id"], "go deeper")
    env.mp.setenv("FAKE_REPLY_MODE", "chat")
    dispatch.poll()
    assert model_arg(fake_args(env, reply=True)) == "opus"


def test_chat_under_task_model_default_runs_on_the_default(env):
    (env.tmp / "dispatch.json").write_text(json.dumps({"task_model": "default"}))
    env.mp.setenv("FAKE_MODE", "chat")
    t = make_chat(env)
    dispatch.poll()
    args = fake_args(env)
    assert model_arg(args) is None and "--tag model:opus" not in args[1]
    assert runs(env)[f"{t['id']}@new"]["model_pick"]["by"] == "default"


def test_intake_decided_once(intake):
    t = add(intake.store, "Build a thing", assignee="claude")
    dispatch.poll()
    dispatch.poll()
    assert len(intake.prompts) == 1


def test_intake_alex_chose_a_model(intake):
    intake.answers.append(TRIVIAL)
    t = add(intake.store, "Hard thing", assignee="claude", tags=["model:opus"])
    dispatch.poll()
    assert intake.prompts == []
    assert intake.store.read()[t["id"]]["tags"] == ["model:opus"]
    with dispatch.state_lock(intake.store) as box:
        assert "model" in box["state"]["intake"][t["id"]]["skipped"]


def test_intake_not_for_subtasks_run_tasks_or_watch_captures(intake):
    parent = add(intake.store, "Parent")
    add(intake.store, "Child", parent=parent["id"], assignee="claude")
    add(intake.store, "From the watch", assignee="claude", capture={"source": "watch", "raw": "x"})
    dispatch.poll()
    assert intake.prompts == []
    old = add(intake.store, "Already ran", assignee="claude")
    with dispatch.state_lock(intake.store) as box:
        box["state"]["runs"][f"{old['id']}@new"] = {"task": old["id"], "status": "done", "attempts": 1}
        box["state"]["intake"] = {}
    dispatch.poll()
    assert intake.prompts == []


def test_intake_call_raises_task_runs_as_today(intake):
    intake.answers.append(RuntimeError("boom"))
    t = add(intake.store, "Write ok.txt", assignee="claude")
    dispatch.poll()
    assert intake.store.read()[t["id"]]["status"] == "done"
    assert intake.store.read()[t["id"]]["tags"] == []
    with dispatch.state_lock(intake.store) as box:
        rec = box["state"]["intake"][t["id"]]
    assert rec["size"] == "hard" and "boom" in rec["error"]


@pytest.mark.parametrize("how", ["coordinator", "off"])
def test_intake_switched_off_makes_no_call(intake, how):
    intake.config(**({"coordinator": False} if how == "coordinator" else {"coord_intake": "off"}))
    t = add(intake.store, "Write ok.txt", assignee="claude")
    dispatch.poll()
    assert intake.prompts == []
    assert intake.store.read()[t["id"]]["status"] == "done"


def test_intake_not_applied_when_the_task_changed_meanwhile(intake):
    def ask(prompt, **kw):
        edit(intake.store, kw["task"], tags=["model:haiku"])   # Alex tags it while the call runs
        return {"text": json.dumps(TRIVIAL), "cost": 0}
    intake.mp.setattr(coordinator, "ask", ask)
    t = add(intake.store, "Write ok.txt", assignee="claude")
    dispatch.poll()
    assert intake.store.read()[t["id"]]["tags"] == ["model:haiku"]
    assert "Sized as small" not in intake.store.read()[t["id"]]["notes"]
    with dispatch.state_lock(intake.store) as box:
        assert box["state"]["intake"][t["id"]]["applied"] is False


# --- the coordinator's intake: split into parts that run as their own sessions (MTD-jc4sr2) ------

SPLIT = {"action": "split", "independent": False, "reason": "three deliverables",
         "subtasks": [{"title": "P1 gather the data", "notes": "from the logs", "size": "trivial"},
                      {"title": "P2 write the report", "notes": "in report.md", "size": "normal"},
                      {"title": "P3 make the chart", "notes": "", "size": "normal"}]}


@pytest.fixture
def split(intake):
    """The intake fixture with coord_intake "split" and the review off (its calls would take answers)."""
    intake.config = lambda **kw: (intake.tmp / "dispatch.json").write_text(
        json.dumps({"coord_intake": "split", "coord_review": "off", **kw}))
    intake.config()
    return intake


def intake_rec(e, tid):
    with dispatch.state_lock(e.store) as box:
        rec = box["state"]["intake"][tid]
        box["state"] = None
    return rec


def intake_prompts(e):
    return [p for p in e.prompts if p["kind"] == "coord-intake"]


def test_split_creates_claude_parts_with_tags_notes_and_the_parent_note(split):
    split.launch.hold = True
    split.answers.append(SPLIT)
    t = add(split.store, "Report on the logs", assignee="claude")
    dispatch.poll()
    [p] = intake_prompts(split)
    assert '"action": "split"' in p["prompt"] and "2 to 6 parts" in p["prompt"]
    rec = intake_rec(split, t["id"])
    assert rec["action"] == "split" and rec["kind"] == "split" and rec["applied"] is True
    assert rec["independent"] is False and len(rec["children"]) == 3
    tasks = split.store.read()
    parts = [tasks[c] for c in rec["children"]]
    assert [x["title"] for x in parts] == ["P1 gather the data", "P2 write the report", "P3 make the chart"]
    assert all(x["parent"] == t["id"] and x["assignee"] == "claude" and x["status"] == "open" for x in parts)
    assert parts[0]["tags"] == ["effort:low", "model:sonnet"] and parts[1]["tags"] == [] and parts[2]["tags"] == []
    assert parts[0]["notes"] == "from the logs" and parts[1]["notes"] == "in report.md"
    note = tasks[t["id"]]["notes"]
    assert ("Split into 3 parts that run one after another, then this task runs last to check the whole "
            "(three deliverables). To run it as one job instead, archive the parts.") in note
    assert tasks[t["id"]]["tags"] == []   # the parent itself is not sized
    assert split.launched == [f"{parts[0]['id']}@new"]   # part 1 first, alone
    assert (dispatch.work_root() / t["id"]).is_dir()      # the scratch folder, made now


def test_split_runs_parts_in_order_then_the_parent_with_their_results(split):
    split.answers.append(SPLIT)
    t = add(split.store, "Report on the logs", assignee="claude")
    dispatch.poll()
    kids = intake_rec(split, t["id"])["children"]
    assert split.launched == [f"{kids[0]}@new"] and split.store.read()[kids[0]]["status"] == "done"
    dispatch.poll()
    assert split.launched[-1] == f"{kids[1]}@new"
    args = (split.tmp / "fake.args").read_text()
    assert "Part 2 of 3" in args and f"show {kids[0]}" in args
    dispatch.poll()
    assert split.launched[-1] == f"{kids[2]}@new"
    assert split.store.read()[t["id"]]["status"] == "open"   # not yet: it runs last
    dispatch.poll()
    assert split.launched == [f"{k}@new" for k in kids] + [f"{t['id']}@new"]
    args = (split.tmp / "fake.args").read_text()
    assert args.count("Result: Wrote the date into ok.txt") == 3
    assert "the parts this task was split into" in args and "Do not redo them" in args
    assert split.store.read()[t["id"]]["status"] == "done"
    # scratch parent: every part ran in the parent's scratch folder
    assert {runs(split)[f"{k}@new"]["cwd"] for k in [*kids, t["id"]]} == {str(dispatch.work_root() / t["id"])}
    dispatch.poll()
    assert len(split.launched) == 4


def test_split_holds_with_the_subtask_hold_do_not_deadlock(env):
    """The parent holds its parts' subtask hold (it is a queued Claude task) and the parts hold the
    parent: a held parent must not count as queued, or nothing ever starts."""
    par = add(env.store, "Big job", assignee="claude")
    with env.store.transaction("claude") as txn:
        kids = [ops.add(txn, f"Part {i}", parent=par["id"], assignee="claude")["id"] for i in (1, 2)]
    tasks, td = env.store.read(), dt.date.today()
    intakes = {par["id"]: {"action": "split", "children": kids}}
    got = dispatch.candidates(tasks, {}, td, 3, hold_subtasks=True, intakes=intakes)
    assert [t["id"] for t in got] == [kids[0]]
    # without the split record it is today's rule: the parent first, its subtasks wait for it
    assert [t["id"] for t in dispatch.candidates(tasks, {}, td, 3, hold_subtasks=True)] == [par["id"]]


def test_split_wait_reasons(split):
    split.launch.hold = True
    split.answers.append(SPLIT)
    t = add(split.store, "Report on the logs", assignee="claude")
    dispatch.poll()
    kids = intake_rec(split, t["id"])["children"]
    split.mp.setattr(dispatch, "unit_active", lambda unit=None: True)
    why = dispatch.wait_reasons(split.store)
    assert kids[0] not in why   # running
    assert why[t["id"]] == "After its 3 parts (3 left)"
    assert why[kids[1]] == "After “P1 gather the data”" and why[kids[2]] == "After “P2 write the report”"


def test_split_part_handed_back_holds_the_parent_and_archiving_releases(split):
    split.answers.append(SPLIT)
    split.mp.setenv("FAKE_MODE", "needs")
    t = add(split.store, "Report on the logs", assignee="claude")
    dispatch.poll()
    kids = intake_rec(split, t["id"])["children"]
    p1 = split.store.read()[kids[0]]
    assert p1["assignee"] is None and "needs-alex" in p1["tags"]
    dispatch.poll()
    assert split.launched == [f"{kids[0]}@new"]   # the parent and the later parts wait
    why = dispatch.wait_reasons(split.store)
    assert why[t["id"]] == "Waiting on “P1 gather the data”: it needs you"
    assert why[kids[1]] == "After “P1 gather the data”"
    split.mp.setenv("FAKE_MODE", "done")
    for k in kids:   # Alex turns it back into one job
        with split.store.transaction("test") as txn:
            ops.archive(txn, k)
    dispatch.poll()
    assert split.launched[-1] == f"{t['id']}@new"
    args = (split.tmp / "fake.args").read_text()
    assert "Do not redo them" not in args and "P1 gather" not in args
    assert split.store.read()[t["id"]]["status"] == "done"


def test_split_tag_opts_one_task_in_under_size(split):
    split.config(coord_intake="size")
    split.launch.hold = True
    split.answers += [SPLIT, SPLIT]
    tagged = add(split.store, "Report on the logs", assignee="claude", tags=["split"])
    plain = add(split.store, "Another report", assignee="claude")
    dispatch.poll()
    by = {p["task"]: p["prompt"] for p in intake_prompts(split)}
    assert '"action": "split"' in by[tagged["id"]] and '"action": "split"' not in by[plain["id"]]
    assert intake_rec(split, tagged["id"])["applied"] is True
    assert len(intake_rec(split, tagged["id"])["children"]) == 3
    rec = intake_rec(split, plain["id"])
    assert rec["action"] == "run" and "children" not in rec   # split answered but not offered: run/normal
    assert [c for c in split.store.read().values() if c["parent"] == plain["id"]] == []


def test_split_tag_works_while_coord_intake_is_off_and_only_tagged_tasks_get_a_call(split):
    split.config(coord_intake="off")
    split.launch.hold = True
    split.answers.append(SPLIT)
    tagged = add(split.store, "Report on the logs", assignee="claude", tags=["split"])
    plain = add(split.store, "Another report", assignee="claude")
    dispatch.poll()
    assert [p["task"] for p in intake_prompts(split)] == [tagged["id"]]
    assert len(intake_rec(split, tagged["id"])["children"]) == 3
    with dispatch.state_lock(split.store) as box:
        assert plain["id"] not in box["state"].get("intake", {})
        box["state"] = None
    split.config(coord_intake="off", coordinator=False)
    t = add(split.store, "Third report", assignee="claude", tags=["split"])
    dispatch.poll()
    assert all(p["task"] != t["id"] for p in intake_prompts(split))


def test_coord_intake_split_skips_backlog_tasks_unless_tagged_split(split):
    """A backlog task is already one Pebble ticket's work (backlog_judge splits tickets), so the
    global split mode only sizes it; Alex's `split` tag still opts it in (MTD-lzci3z)."""
    split.launch.hold = True
    split.answers += [SPLIT, SPLIT]
    ticket = add(split.store, "MTD-x: do the ticket", assignee="claude", tags=["backlog"])
    tagged = add(split.store, "MTD-y: do the ticket", assignee="claude", tags=["backlog", "split"])
    dispatch.poll()
    prompts = {p["task"]: p["prompt"] for p in intake_prompts(split)}
    assert '"action": "split"' not in prompts[ticket["id"]]
    assert '"action": "split"' in prompts[tagged["id"]]
    tasks = split.store.read()
    assert [c for c in tasks.values() if c["parent"] == ticket["id"]] == []


@pytest.mark.parametrize("mode", ["size", "off"])
def test_coord_intake_size_or_off_never_offers_or_applies_split(split, mode):
    split.config(coord_intake=mode, **({"coordinator": False} if mode == "off" else {}))
    split.answers.append(SPLIT)
    t = add(split.store, "Report on the logs", assignee="claude")
    dispatch.poll()
    assert all('"action": "split"' not in p["prompt"] for p in split.prompts)
    assert [c for c in split.store.read().values() if c["parent"] == t["id"]] == []
    assert split.store.read()[t["id"]]["status"] == "done"   # ran as one


def test_split_not_offered_with_open_subtasks_or_a_repeat(split):
    split.launch.hold = True
    split.answers += [SPLIT, SPLIT]
    has = add(split.store, "Has steps", assignee="claude")
    with split.store.transaction("claude") as txn:
        ops.add(txn, "A step of its own", parent=has["id"])
    rep = add(split.store, "Weekly report", assignee="claude", repeat=ops.make_repeat("1w"))
    dispatch.poll()
    for p in intake_prompts(split):
        assert '"action": "split"' not in p["prompt"]
    assert "children" not in intake_rec(split, has["id"]) and "children" not in intake_rec(split, rep["id"])


def test_split_not_applied_when_the_task_changed_meanwhile(split):
    def ask(prompt, **kw):
        edit(split.store, kw["task"], assignee=None)   # Alex takes it back while the call runs
        return {"text": json.dumps(SPLIT), "cost": 0}
    split.mp.setattr(coordinator, "ask", ask)
    t = add(split.store, "Report on the logs", assignee="claude")
    dispatch.poll()
    assert [c for c in split.store.read().values() if c["parent"] == t["id"]] == []
    assert "Split into" not in split.store.read()[t["id"]]["notes"]
    rec = intake_rec(split, t["id"])
    assert rec["applied"] is False and "children" not in rec


# --- the coordinator's intake: plan first on Fable (MTD-qlekld) ---------------------------------

PLAN = {"action": "plan", "reason": "needs a design"}


@pytest.fixture
def plan(split):
    split.config = lambda **kw: (split.tmp / "dispatch.json").write_text(
        json.dumps({"coord_intake": "size", "coord_review": "off", **kw}))
    split.config()
    return split


def test_plan_creates_a_fable_subtask_and_the_parent_note(plan):
    plan.config(coord_plan=True)
    plan.launch.hold = True
    plan.answers.append(PLAN)
    t = add(plan.store, "Build the thing", assignee="claude")
    dispatch.poll()
    [p] = intake_prompts(plan)
    assert '"action": "plan"' in p["prompt"] and '"action": "split"' not in p["prompt"]
    rec = intake_rec(plan, t["id"])
    assert rec["action"] == "plan" and rec["kind"] == "plan" and rec["applied"] is True
    tasks = plan.store.read()
    [kid] = [c for c in tasks.values() if c["parent"] == t["id"]]
    assert rec["children"] == [kid["id"]]
    assert kid["title"] == "Plan: Build the thing" and kid["assignee"] == "claude"
    assert set(kid["tags"]) == {"model:fable", "effort:high"} and "do none of the work" in kid["notes"].lower()
    assert "Planning first on Fable (needs a design); this task runs after the plan. Archive the Plan subtask to skip it." \
        in tasks[t["id"]]["notes"]
    assert plan.launched == [f"{kid['id']}@new"]   # the parent waits


def test_plan_run_uses_fable_high_then_the_parent_gets_the_plan(plan):
    plan.config(coord_plan=True)
    plan.answers.append(PLAN)
    t = add(plan.store, "Build the thing", assignee="claude")
    dispatch.poll()
    kid = intake_rec(plan, t["id"])["children"][0]
    assert plan.launched == [f"{kid}@new"]
    args = (plan.tmp / "fake.args").read_text().split("\0")
    assert args[args.index("--model") + 1] == "fable" and args[args.index("--effort") + 1] == "high"
    assert "planning step for its parent" in args[1] and "Part 1 of 1" not in args[1]
    assert plan.store.read()[t["id"]]["status"] == "open"
    dispatch.poll()
    assert plan.launched == [f"{kid}@new", f"{t['id']}@new"]
    args = (plan.tmp / "fake.args").read_text().split("\0")
    assert "--model" not in args
    assert "Result: Wrote the date into ok.txt" in args[1]
    assert "A Fable session already planned this" in args[1] and "do not start another Fable subagent" in args[1]
    assert "do only what is left" not in args[1]
    assert plan.store.read()[t["id"]]["status"] == "done"


def test_plan_parent_waits_with_a_reason_and_archiving_releases_it(plan):
    plan.config(coord_plan=True)
    plan.answers.append(PLAN)
    plan.mp.setenv("FAKE_MODE", "needs")
    t = add(plan.store, "Build the thing", assignee="claude")
    dispatch.poll()
    kid = intake_rec(plan, t["id"])["children"][0]
    assert plan.store.read()[kid]["assignee"] is None   # handed back to Alex
    dispatch.poll()
    assert plan.launched == [f"{kid}@new"]
    assert dispatch.wait_reasons(plan.store)[t["id"]].startswith("Waiting on")
    plan.mp.setenv("FAKE_MODE", "done")
    with plan.store.transaction("test") as txn:
        ops.archive(txn, kid)
    dispatch.poll()
    assert plan.launched[-1] == f"{t['id']}@new"
    assert "already planned this" not in (plan.tmp / "fake.args").read_text()


def test_plan_not_offered_without_coord_plan_or_tag(plan):
    plan.answers += [PLAN, PLAN]
    t = add(plan.store, "Build the thing", assignee="claude")
    dispatch.poll()
    assert all('"action": "plan"' not in p["prompt"] for p in plan.prompts)
    assert [c for c in plan.store.read().values() if c["parent"] == t["id"]] == []
    assert plan.store.read()[t["id"]]["status"] == "done"   # the answer was not offered: ran as one


def test_plan_tag_opts_one_task_in_even_while_coord_intake_is_off(plan):
    plan.config(coord_intake="off")
    plan.launch.hold = True
    plan.answers.append(PLAN)
    tagged = add(plan.store, "Build the thing", assignee="claude", tags=["plan"])
    plain = add(plan.store, "Another thing", assignee="claude")
    dispatch.poll()
    assert [p["task"] for p in intake_prompts(plan)] == [tagged["id"]]
    assert len(intake_rec(plan, tagged["id"])["children"]) == 1
    with dispatch.state_lock(plan.store) as box:
        assert plain["id"] not in box["state"].get("intake", {})
        box["state"] = None
    plan.config(coord_intake="off", coordinator=False)
    t = add(plan.store, "Third thing", assignee="claude", tags=["plan"])
    dispatch.poll()
    assert all(p["task"] != t["id"] for p in intake_prompts(plan))


def test_plan_and_split_both_offered_when_both_allowed(plan):
    plan.config(coord_intake="split", coord_plan=True)
    plan.launch.hold = True
    t = add(plan.store, "Build the thing", assignee="claude")
    dispatch.poll()
    [p] = intake_prompts(plan)
    assert '"action": "plan"' in p["prompt"] and '"action": "split"' in p["prompt"]


def test_plan_not_offered_with_a_size_tag(plan):
    plan.config(coord_plan=True)
    t = add(plan.store, "Build the thing", assignee="claude", tags=["plan", "model:opus"])
    dispatch.poll()
    assert intake_prompts(plan) == []


# --- chats (docs/chat.md) ----------------------------------------------------------

def make_chat(env, text="What is in this folder?", **kw):
    from magictodo import chat
    return chat.create(env.store, text, **{"source": "test", **kw})


def test_chat_first_turn_uses_chat_prompt_and_stays_open(env):
    env.mp.setenv("FAKE_MODE", "chat")
    t = make_chat(env, "What is in this folder?\nAnd the second line.")
    assert t["chat"] == {"about": None} and t["assignee"] == "claude" and t["title"] == "What is in this folder?"
    dispatch.poll()
    key = f"{t['id']}@new"
    args = (env.tmp / "fake.args").read_text().split("\0")
    prompt = args[1]
    assert "talking to you from his to-do app" in prompt and "STATUS" in prompt   # says not to
    assert prompt.rstrip().endswith("What is in this folder?\nAnd the second line.")
    assert str(dispatch.TODO) in prompt and "never do the work" in prompt and "--assign claude" in prompt
    assert f"attach {t['id']} FILE" in prompt and "](attachment:<ID>)" in prompt   # how to show an image
    assert not (env.tmp / "fake.args.reply").exists()       # no ask_status resume
    got = env.store.read()[t["id"]]
    assert got["status"] == "open" and got["assignee"] == "claude" and got["notes"] == t["notes"]
    r = runs(env)[key]
    assert r["status"] == "done" and r["outcome"] == "chat"
    assert env.notes == []                                    # a short turn: no push
    assert [s for s in env.store.steps(task=t["id"]) if s["kind"] == "result"][0]["summary"] == "The answer is 42."


def test_chat_ending_with_a_status_line_is_still_a_chat(env):
    env.mp.setenv("FAKE_MODE", "chatstat")
    t = make_chat(env)
    dispatch.poll()
    got = env.store.read()[t["id"]]
    assert got["status"] == "open" and got["assignee"] == "claude" and "needs-alex" not in got["tags"]
    assert runs(env)[f"{t['id']}@new"]["outcome"] == "chat"


def test_chat_about_a_task_names_it_in_the_prompt(env):
    env.mp.setenv("FAKE_MODE", "chat")
    folder = str(env.tmp / "proj")
    a = add(env.store, "Polish widgets", notes="the brass ones", assignee_cwd=folder)
    add(env.store, "Buff the big one", parent=a["id"])
    t = make_chat(env, "what is left?", about=a["id"])
    assert t["assignee_cwd"] == folder
    dispatch.poll()
    prompt = (env.tmp / "fake.args").read_text().split("\0")[1]
    assert "Polish widgets" in prompt and "the brass ones" in prompt and "Buff the big one" in prompt
    assert (env.tmp / "fake.cwd").read_text().strip() == folder


def test_chat_about_a_part_quotes_it_in_the_prompt(env):
    """docs/design-skimmable-output.md 2.3: Chat on a part of a result quotes that part; the title is what he typed."""
    env.mp.setenv("FAKE_MODE", "chat")
    a = add(env.store, "Polish widgets", assignee_cwd=str(env.tmp / "proj"))
    t = make_chat(env, "why this one?", about=a["id"], quote="Decisions I made\nkept the old name")
    assert t["chat"]["quote"].startswith("Decisions I made") and t["title"] == "why this one?"
    dispatch.poll()
    prompt = (env.tmp / "fake.args").read_text().split("\0")[1]
    assert "## The part he means" in prompt and "> kept the old name" in prompt
    assert "quote" not in make_chat(env, "hi", quote="ignored without about")["chat"]


def test_chat_about_a_view_lists_what_it_showed(env):
    """UI 15b: Chat about this on a list writes the view's name, query and items (in order) into the prompt."""
    env.mp.setenv("FAKE_MODE", "chat")
    a, b = add(env.store, "Clean toilets"), add(env.store, "Buy filters")
    t = make_chat(env, "which first?", view=chat.check_view({"name": "Today", "query": "due:today", "ids": [b["id"], "gone", a["id"]]}),
                  quote="Buy filters")
    assert t["chat"]["view"] == {"name": "Today", "query": "due:today", "ids": [b["id"], a["id"]]}
    assert t["chat"]["quote"] == "Buy filters" and t["title"] == "which first?"
    dispatch.poll()
    prompt = (env.tmp / "fake.args").read_text().split("\0")[1]
    assert 'the view "Today" (filter `due:today`)' in prompt and "It showed 2 items" in prompt
    assert prompt.index(f"Buy filters (id {b['id']})") < prompt.index(f"Clean toilets (id {a['id']})")
    assert "## The part he means" in prompt
    with pytest.raises(TodoError):
        chat.check_view({"ids": "nope"})
    assert chat.check_view(None) is None and len(chat.check_view({"ids": [str(i) for i in range(999)]})["ids"]) == chat.VIEW_IDS_MAX


def test_chat_reply_sends_the_text_verbatim_and_settles_as_chat(env):
    env.mp.setenv("FAKE_MODE", "chat")
    env.mp.setenv("FAKE_REPLY_MODE", "chat")
    t = make_chat(env)
    dispatch.poll()
    key = f"{t['id']}@new"
    dispatch.queue_reply(env.store, t["id"], "  and the next thing?  ")
    dispatch.poll()
    assert env.launched == [key, f"reply:{key}"]
    args = (env.tmp / "fake.args.reply").read_text().split("\0")
    assert args[1] == "and the next thing?" and "--resume" in args
    got = env.store.read()[t["id"]]
    assert got["status"] == "open" and got["assignee"] == "claude"
    r = runs(env)[key]
    assert r["status"] == "done" and r["outcome"] == "chat" and r["replies"][0]["status"] == "done"
    assert not [s for s in env.store.steps(task=t["id"]) if "No STATUS" in s["summary"]]


def test_chat_message_before_the_first_run_is_answered_after_it(env):
    """todo szs8: a second message sent before the dispatcher has started the chat waits in the state
    (no run yet), goes onto the first run when it is made, and is answered once that turn ends."""
    from magictodo import runs as runs_mod
    env.mp.setenv("FAKE_MODE", "chat")
    env.mp.setenv("FAKE_REPLY_MODE", "chat")
    t = make_chat(env)
    key = f"{t['id']}@new"
    data, _ = runs_mod.reply(env.store, "test", t["id"], "and also this")
    assert data["run"] is None and data["step"]["run"] == key and data["step"]["data"]["from"] == "alex"
    assert runs_mod.activity(env.store, t["id"])[0]["can_reply"]
    assert env.store.dispatch_meta("early")[key][0]["text"] == "and also this"
    dispatch.poll()                                   # the first turn runs; the message is now on its run
    assert env.store.dispatch_meta("early") == {}
    assert runs(env)[key]["replies"][0]["status"] == "queued"
    assert "and also this" not in (env.tmp / "fake.args").read_text()
    dispatch.poll()
    assert env.launched == [key, f"reply:{key}"]
    assert (env.tmp / "fake.args.reply").read_text().split("\0")[1] == "and also this"
    assert runs(env)[key]["replies"][0]["status"] == "done"


def test_chat_message_before_the_session_id_waits_for_the_first_turn(env):
    """todo szs8: the run is made but its stream hasn't given a session yet: the message is queued on it
    and waits; the reply starts only after the first turn has ended."""
    from magictodo import runs as runs_mod
    env.mp.setenv("FAKE_MODE", "chat")
    env.mp.setenv("FAKE_REPLY_MODE", "chat")
    env.launch.hold = True
    t = make_chat(env)
    dispatch.poll()
    key = env.launched[0]
    assert not runs(env)[key].get("session_id")
    data, _ = runs_mod.reply(env.store, "test", t["id"], "second thought")
    assert data["run"]["key"] == key and runs(env)[key]["replies"][0]["status"] == "queued"
    env.mp.setattr(dispatch, "unit_active", lambda unit=None: True)
    dispatch.poll()
    assert env.launched == [key]                      # the first turn is still going
    env.launch.hold = False
    env.mp.setattr(dispatch, "unit_active", lambda unit=None: False)
    dispatch.run(key)
    dispatch.poll()
    assert env.launched == [key, f"reply:{key}"]
    assert runs(env)[key]["replies"][0]["status"] == "done"


def test_chat_message_survives_a_retried_first_turn(env):
    """todo szs8: the first turn dies before it has a session and is started again: the new run record
    keeps the queued message, and no reply starts against a run with no session."""
    from magictodo import runs as runs_mod
    env.mp.setenv("FAKE_MODE", "chat")
    env.launch.hold = True
    t = make_chat(env)
    dispatch.poll()
    key = env.launched[0]
    runs_mod.reply(env.store, "test", t["id"], "hello again")
    dispatch.poll()                                   # its unit is gone: interrupted, then started again
    assert env.launched == [key, key]
    r = runs(env)[key]
    assert r["attempts"] == 2 and [x["text"] for x in r["replies"]] == ["hello again"]
    assert r["replies"][0]["status"] == "queued"


def test_a_job_without_a_session_still_takes_no_reply(env):
    from magictodo import runs as runs_mod
    from magictodo.model import Conflict
    t = add(env.store, "Job", assignee="claude")
    with pytest.raises(Conflict, match="no Claude session"):
        runs_mod.reply(env.store, "test", t["id"], "hello")


def handed_back_job(env, folder):
    env.mp.setenv("FAKE_MODE", "needs")
    a = add(env.store, "Fix router", assignee="claude", assignee_cwd=folder)
    dispatch.poll()
    assert "needs-alex" in env.store.read()[a["id"]]["tags"]
    return a


def test_chat_about_a_waiting_job_forks_its_session(env):
    """todo 8fgc: a chat from a job's reply box resumes a copy of the job's session, in its folder, and
    can send Alex's answer back to the job (todo reply)."""
    folder = env.tmp / "proj"
    folder.mkdir()
    a = handed_back_job(env, str(folder))
    t = make_chat(env, "why do you need it?", about=a["id"])
    assert t["chat"]["fork"] == "s1" and t["assignee_cwd"] == str(folder)
    env.mp.setattr(runner, "transcript_exists", lambda sid: sid == "s1")
    env.mp.setenv("FAKE_REPLY_MODE", "chat")
    dispatch.poll()
    args = (env.tmp / "fake.args.reply").read_text().split("\0")
    assert args[args.index("--resume") + 1] == "s1" and "--fork-session" in args
    prompt = args[1]
    assert "copy of your session" in prompt and f"reply {a['id']}" in prompt and "Fix router" in prompt
    assert prompt.rstrip().endswith("why do you need it?")
    assert (env.tmp / "fake.cwd.reply").read_text().strip() == str(folder)
    r = runs(env)[f"{t['id']}@new"]
    assert r["status"] == "done" and r["outcome"] == "chat"
    job = runs(env)[f"{a['id']}@new"]
    assert not job.get("replies")                            # the job itself is untouched


def test_chat_about_a_job_whose_transcript_is_gone_starts_fresh_with_its_question(env):
    folder = env.tmp / "proj"
    folder.mkdir()
    a = handed_back_job(env, str(folder))
    t = make_chat(env, "why?", about=a["id"])
    env.mp.setattr(runner, "transcript_exists", lambda sid: False)
    env.mp.setenv("FAKE_MODE", "chat")
    dispatch.poll()
    args = (env.tmp / "fake.args").read_text().split("\0")
    assert "--resume" not in args and "--fork-session" not in args
    assert "talking to you from his to-do app" in args[1] and f"reply {a['id']}" in args[1]
    assert "Need the router password" in args[1]


def test_chat_about_a_ticket_runs_in_its_project_and_can_answer_it(env):
    from magictodo import chat
    folder = env.tmp / "proj"
    folder.mkdir()
    env.mp.setenv("FAKE_MODE", "chat")
    t = make_chat(env, "which is cheaper?", ticket=chat.check_ticket(
        {"project": str(folder), "id": "MTD-ab12", "title": "Ask Alex: which router?"}))
    assert t["assignee_cwd"] == str(folder) and t["chat"]["ticket"]["id"] == "MTD-ab12"
    dispatch.poll()
    prompt = (env.tmp / "fake.args").read_text().split("\0")[1]
    assert "Pebble ticket MTD-ab12" in prompt and "which router?" in prompt
    assert "ticket show MTD-ab12" in prompt and "ticket answer MTD-ab12" in prompt
    assert (env.tmp / "fake.cwd").read_text().strip() == str(folder)
    for bad in ({"project": "rel/path", "id": "MTD-1"}, {"project": str(folder), "id": "x; rm"}, "MTD-1",
                {"project": str(env.tmp / "nope"), "id": "MTD-1"}):
        with pytest.raises(TodoError):
            chat.check_ticket(bad)


def test_chat_is_not_held_by_a_busy_folder_or_by_the_reserve(env):
    env.launch.hold = True
    env.mp.setattr(dispatch, "unit_active", lambda unit=None: True)
    shared = str(env.tmp / "shared")
    add(env.store, "Job", assignee="claude", assignee_cwd=shared)
    dispatch.poll()
    assert len(env.launched) == 1
    t = make_chat(env, "hello", cwd=shared)
    from magictodo import quota
    env.mp.setattr(quota, "reserve_hold", lambda us=None: "held by the reserve")
    assert dispatch.wait_reasons(env.store)[t["id"]] == "Starting…"
    dispatch.poll()
    assert env.launched[-1] == f"{t['id']}@new"
    # and it does not hold the folder: a second job there still waits only for the first
    other = add(env.store, "Job two", assignee="claude", assignee_cwd=shared, tags=[dispatch.pace.EXEMPT_TAG])
    assert dispatch.wait_reasons(env.store)[other["id"]].startswith("Same folder as “Job”")


def test_chat_goes_before_new_jobs_and_counts_against_the_limit(env):
    env.launch.hold = True
    env.mp.setattr(dispatch, "unit_active", lambda unit=None: True)
    env.tmp.joinpath("dispatch.json").write_text(json.dumps({"max_parallel": 1}))
    add(env.store, "Older job", assignee="claude")
    t = make_chat(env, "hello")
    dispatch.poll()
    assert env.launched == [f"{t['id']}@new"]
    dispatch.poll()
    assert len(env.launched) == 1                             # still one slot


def test_chat_push_only_after_a_long_turn(env):
    env.mp.setenv("FAKE_MODE", "chat")
    env.tmp.joinpath("dispatch.json").write_text(json.dumps({"chat_push_after_s": 0}))
    t = make_chat(env, "hello")
    dispatch.poll()
    assert env.notes == [(t["title"], "Claude replied: The answer is 42.")]
    assert env.pushes[0]["tag"] == f"magictodo-chat-{t['id']}" and env.pushes[0]["url"].endswith(f"#/i/task/{t['id']}")


def test_chat_from_the_watch_pushes_every_answer_with_a_reply_button(env):
    """docs/watch-chat.md: a chat started on the watch pushes even a short turn, whole, with a spoken Reply;
    a reply from the app turns that off, one from a notification (source ha) back on."""
    from magictodo import chat, runs
    env.mp.setenv("FAKE_MODE", "chat")
    t = make_chat(env, "hello", source="watch")
    assert t["chat"] == {"about": None, "wrist": True}
    dispatch.poll()
    assert env.notes[0][0] == f"Claude: {t['title']}" and env.notes[0][1].startswith("The answer is 42.\n")
    acts = env.pushes[0]["actions"]
    assert acts[0] == {"action": f"MAGICTODO_REPLY_{t['id']}", "title": "Reply", "behavior": "textInput"}
    assert env.pushes[0]["tag"] == f"magictodo-chat-{t['id']}"
    runs.reply(env.store, "web", t["id"], "and now?")
    assert "wrist" not in env.store.read()[t["id"]]["chat"]
    runs.reply(env.store, "ha", t["id"], "spoken")
    assert env.store.read()[t["id"]]["chat"]["wrist"] is True
    assert chat.wrist_meta({"wrist": True}, "watch") is None and chat.wrist_meta({}, "keep") is None


def test_chats_go_by_when_alex_last_spoke(env):
    """todo sb03: a message stamps chat.said; the chat lists put the chat Alex spoke in last first."""
    from magictodo import chatsearch, runs
    env.mp.setenv("FAKE_MODE", "chat")
    old = make_chat(env, "old one")
    dispatch.poll()
    new = make_chat(env, "new one")
    dispatch.poll()
    with env.store.transaction("test") as txn:
        txn.set(new["id"], created="2026-11-01T09:00:00-08:00")
        txn.set(old["id"], created="2026-10-01T09:00:00-08:00")
        txn.emit("edit", new["id"])
        txn.emit("edit", old["id"])
    assert [t["id"] for t in chatsearch.chats(env.store)][:2] == [new["id"], old["id"]]
    runs.reply(env.store, "web", old["id"], "back to this")
    said = env.store.read()[old["id"]]["chat"]["said"]
    assert said and env.store.read()[old["id"]]["chat"]["about"] is None
    assert [t["id"] for t in chatsearch.chats(env.store)][:2] == [old["id"], new["id"]]


def test_glance_lists_open_chats_for_the_watch(env):
    from magictodo import chatsearch, views
    t = make_chat(env, "**What** is up?")
    got = chatsearch.for_watch(env.store)
    assert got == [{"id": t["id"], "title": "**What** is up?", "running": True, "turns": [{"w": "d", "t": "What is up?"}]}]
    assert views.glance(env.store.read(), {}, dt.date.today(), 0, got)["chats"] == got


def test_chat_has_no_intake_and_never_reaches_alexs_lists(env):
    from magictodo import views
    t = make_chat(env, "hello")
    tasks = env.store.read()
    assert dispatch.needs_intake(tasks, {}, {t["id"]: {}}, {}, dt.date.today(), {"route": True}) == []
    assert t["id"] not in views.alexs_due(tasks, dt.date.today())
    assert t["id"] not in {n["id"] for n in views.glance(tasks, {}, dt.date.today())["due"]}


def test_stopping_a_chat_keeps_it_claudes(env):
    t = make_chat(env, "hello")
    key = f"{t['id']}@new"
    with env.store.dispatch_state() as box:
        box["state"]["runs"][key] = {"task": t["id"], "status": "running", "title": "x", "cwd": "/tmp", "attempts": 1}
    dispatch.TASKS.taken_back(env.store, {"task": t["id"]})
    assert env.store.read()[t["id"]]["assignee"] == "claude"


# --- recovery: resume, reboots, reply retry --------------------------------------

def _has_transcript(env, sid="s1"):
    from magictodo import runner
    env.mp.setattr(runner, "transcript_exists", lambda s: s == sid)


def test_interrupted_run_resumes_its_session(env):
    _has_transcript(env)
    env.mp.setattr(dispatch.runner, "rebooted_since", lambda stamp: False)
    t = add(env.store, "Job", assignee="claude")
    key = f"{t['id']}@new"
    env.launch.hold = True
    dispatch.poll()
    with dispatch.state_lock(env.store) as box:       # the first launch got as far as a session id
        box["state"]["runs"][key]["session_id"] = "s1"
    env.launch.hold = False
    dispatch.poll()                                   # interrupted -> relaunched
    r = runs(env)[key]
    assert r["status"] == "done" and r["attempts"] == 2 and r["resumed_from"] == "s1"
    args = (env.tmp / "fake.args.reply").read_text().split("\0")   # the fake files --resume as ".reply"
    assert args[args.index("--resume") + 1] == "s1"
    assert "cut off" in args[args.index("-p") + 1] and "STATUS" in args[args.index("-p") + 1]


def test_quota_block_resumes_its_session(env):
    _has_transcript(env)
    env.mp.setenv("FAKE_MODE", "quota")
    env.mp.setenv("FAKE_RESET_AT", str(int(time.time()) + 86400))
    t = add(env.store, "Big", assignee="claude")
    dispatch.poll()
    key = f"{t['id']}@new"
    assert runs(env)[key]["status"] == "blocked" and runs(env)[key]["session_id"] == "s1"
    with dispatch.state_lock(env.store) as box:
        box["state"]["runs"][key]["quota_until"] = "2026-01-01T00:00:00-08:00"
    env.mp.setenv("FAKE_MODE", "done")
    dispatch.poll()
    r = runs(env)[key]
    assert r["status"] == "done" and r["attempts"] == 1 and r["resumed_from"] == "s1"


def test_no_transcript_means_a_fresh_run(env):
    env.mp.setattr(dispatch.runner, "transcript_exists", lambda s: False)
    t = add(env.store, "Job", assignee="claude")
    env.launch.hold = True
    dispatch.poll()
    with dispatch.state_lock(env.store) as box:
        box["state"]["runs"][f"{t['id']}@new"]["session_id"] = "s1"
    env.launch.hold = False
    dispatch.poll()
    r = runs(env)[f"{t['id']}@new"]
    assert r["status"] == "done" and "resumed_from" not in r
    assert not (env.tmp / "fake.args.reply").exists()


def test_failed_resume_falls_back_to_fresh(env):
    _has_transcript(env)
    t = add(env.store, "Job", assignee="claude")
    key = f"{t['id']}@new"
    env.launch.hold = True
    dispatch.poll()
    with dispatch.state_lock(env.store) as box:
        box["state"]["runs"][key]["session_id"] = "s1"
    env.launch.hold = False
    env.mp.setenv("FAKE_REPLY_MODE", "nosession")      # the resumed claude cannot load the session
    dispatch.poll()
    r = runs(env)[key]
    assert r["status"] == "failed" and r["resume_failed"] and r["attempts"] == 2
    env.mp.setenv("FAKE_REPLY_MODE", "done")
    with dispatch.state_lock(env.store) as box:       # past the backoff
        box["state"]["runs"][key]["finished"] = "2020-01-01T00:00:00"
    dispatch.poll()
    r = runs(env)[key]
    assert r["status"] == "done" and r["attempts"] == 3 and "resumed_from" not in r


def test_reboot_does_not_use_an_attempt(env):
    env.mp.setattr(dispatch.runner, "rebooted_since", lambda stamp: True)
    t = add(env.store, "Job", assignee="claude")
    env.launch.hold = True
    for _ in range(5):                                # more reboots than max_attempts (3)
        dispatch.poll()
    r = runs(env)[f"{t['id']}@new"]
    assert r["attempts"] == 1 and r["reboots"] == 4 and len(env.launched) == 5
    assert env.store.read()[t["id"]]["assignee"] == "claude"
    assert "rebooted" in [s["summary"] for s in env.store.steps(task=t["id"]) if s["kind"] == "error"][0]


def test_reboot_loop_is_capped(env):
    env.mp.setattr(dispatch.runner, "rebooted_since", lambda stamp: True)
    t = add(env.store, "Job", assignee="claude")
    env.launch.hold = True
    for _ in range(12):
        dispatch.poll()
    r = runs(env)[f"{t['id']}@new"]
    assert r["reboots"] == 5 and r["attempts"] >= 2    # after 5 free reboots attempts count again
    assert env.store.read()[t["id"]]["assignee"] is None   # and it ends up handed back


def test_boot_time_helpers():
    from magictodo import runner
    assert runner.boot_time() is not None
    assert runner.rebooted_since("2000-01-01T00:00:00")
    assert not runner.rebooted_since("2999-01-01T00:00:00")
    assert not runner.transcript_exists("nonexistent-session-id")


def test_interrupted_reply_is_retried_once(env):
    env.mp.setenv("FAKE_MODE", "needs")
    t = add(env.store, "Fix router", assignee="claude")
    dispatch.poll()
    dispatch.queue_reply(env.store, t["id"], "go on")
    env.launch.hold = True
    dispatch.poll()                                   # reply starts; its unit dies
    dispatch.poll()                                   # requeued and started again at once
    r = runs(env)[f"{t['id']}@new"]
    assert env.launched == [f"{t['id']}@new", f"reply:{t['id']}@new", f"reply:{t['id']}@new"]
    assert r["replies"][0]["retried"] and r["replies"][0]["status"] == "running"
    env.notes.clear()
    dispatch.poll()                                   # dies again: now it is final
    r = runs(env)[f"{t['id']}@new"]
    assert r["status"] == "handed_back" and r["replies"][0]["status"] == "failed"
    assert env.notes and "not answered" in env.notes[0][1]


def test_retried_reply_completes(env):
    env.mp.setenv("FAKE_MODE", "needs")
    t = add(env.store, "Fix router", assignee="claude")
    dispatch.poll()
    dispatch.queue_reply(env.store, t["id"], "go on")
    env.launch.hold = True
    dispatch.poll()
    env.launch.hold = False
    env.mp.setenv("FAKE_REPLY_MODE", "done")
    dispatch.poll()
    r = runs(env)[f"{t['id']}@new"]
    assert r["replies"][0]["status"] == "done" and r["replies"][0]["retried"]
    assert "go on" in (env.tmp / "fake.args.reply").read_text()


# --- incognito chats (todo smwj, docs/chat.md "Incognito") ------------------------------

SECRET = "zebra-umbrella-7731"


def incognito(env, text=f"Tell me about {SECRET}", **kw):
    env.mp.setenv("FAKE_MODE", "chat")
    env.mp.setenv("CLAUDE_CONFIG_DIR", str(env.tmp / "claudecfg"))
    return make_chat(env, text, incognito=True, **kw)


def test_incognito_chat_runs_sandboxed_in_its_own_folder(env):
    from magictodo import chat
    (env.tmp / "dispatch.json").write_text(json.dumps({"chat_push_after_s": 0}))   # every turn would push
    proj = str(env.tmp / "proj")
    t = incognito(env, cwd=proj)
    folder = chat.incognito_dir(t["id"])
    assert t["chat"] == {"about": None, "incognito": True, "project": proj}
    assert t["assignee_cwd"] == str(folder) and folder.is_dir()
    dispatch.poll()
    assert (env.tmp / "fake.cwd").read_text().strip() == str(folder)
    args = (env.tmp / "fake.args").read_text().split("\0")
    prompt = args[1]
    assert "This chat is incognito" in prompt and proj in prompt and "attach" not in prompt and "tasks.json" in prompt
    assert args[args.index("--permission-mode") + 1] == "dontAsk"
    settings = json.loads(args[args.index("--settings") + 1])
    assert settings["sandbox"]["enabled"] and not settings["sandbox"]["allowUnsandboxedCommands"]
    assert f"Edit(/{folder}/**)" in settings["permissions"]["allow"] and "--strict-mcp-config" in args
    r = runs(env)[f"{t['id']}@new"]
    assert r["outcome"] == "chat" and r["incognito"] and r["title"] == "(incognito chat)"
    assert env.notes == []   # never pushed: its words would sit in the phone's notification history
    dispatch.queue_reply(env.store, t["id"], "more")
    env.mp.setenv("FAKE_REPLY_MODE", "chat")
    dispatch.poll()
    rargs = (env.tmp / "fake.args.reply").read_text().split("\0")
    assert rargs[rargs.index("--permission-mode") + 1] == "dontAsk" and "--settings" in rargs


def test_a_plain_chat_is_not_sandboxed(env):
    t = make_chat(env, "hello")
    env.mp.setenv("FAKE_MODE", "chat")
    dispatch.poll()
    args = (env.tmp / "fake.args").read_text().split("\0")
    assert args[args.index("--permission-mode") + 1] == "bypassPermissions" and "--settings" not in args
    assert "incognito" not in runs(env)[f"{t['id']}@new"]


def test_incognito_chat_never_reaches_the_exports_or_snapshots(env):
    from magictodo import snapshot
    keep = add(env.store, "Real task")
    t = incognito(env)
    dispatch.poll()
    data = env.store.dir
    for name in ("tasks.json", "events.jsonl"):
        text = (data / name).read_text()
        assert SECRET not in text and t["id"] not in text and keep["id"] in text
    env.store.export(backup=True)   # the hourly .db copy
    assert SECRET.encode() not in (data / "todo-backup.db").read_bytes()
    snap = snapshot.snapshot(data)
    for p in snap.iterdir():
        assert SECRET.encode() not in p.read_bytes(), p
    assert SECRET in env.store.read()[t["id"]]["notes"]   # the live database still has it


def test_purge_erases_every_trace(env):
    from magictodo import chat, metrics
    t = incognito(env)
    dispatch.poll()
    tid, folder = t["id"], chat.incognito_dir(t["id"])
    (folder / "scratch.py").write_text("print(1)")
    cfgdir = env.tmp / "claudecfg"
    proj = cfgdir / "projects" / chat.project_slug(folder)
    proj.mkdir(parents=True)
    (proj / "s1.jsonl").write_text(SECRET)
    (cfgdir / "file-history" / "s1").mkdir(parents=True)
    logs = dispatch.ddir() / "logs"
    assert any(p.name.startswith(f"{tid}_") for p in logs.iterdir())
    other = add(env.store, "Real task")
    from magictodo.model import TodoError
    with pytest.raises(TodoError):
        chat.purge(env.store, other["id"])
    chat.purge(env.store, tid)
    assert tid not in env.store.read() and other["id"] in env.store.read()
    assert env.store.steps(task=tid) == [] and not [r for r in runs(env).values() if r["task"] == tid]
    assert env.store.events(tid) == []
    assert not folder.exists() and not proj.exists() and not (cfgdir / "file-history" / "s1").exists()
    assert not any(p.name.startswith(f"{tid}_") for p in logs.iterdir())
    rows = [dict(r) for r in metrics.connect().execute("SELECT * FROM claude_calls WHERE task = ?", (tid,))]
    assert rows and all(r["result_event"] is None and r["cwd"] == "incognito" for r in rows)
    for p in env.store.db_path.parent.glob(env.store.db_path.name + "*"):   # the .db, -wal, -shm
        assert SECRET.encode() not in p.read_bytes(), p


def test_sweep_erases_idle_incognito_chats_only(env):
    from magictodo import chat
    t = incognito(env)
    plain = make_chat(env, "plain")
    dispatch.poll()
    assert chat.sweep(env.store) == []
    later = dt.datetime.now().astimezone() + dt.timedelta(minutes=31)   # the 30 min backup timer
    assert chat.sweep(env.store, now=later) == [t["id"]]
    assert t["id"] not in env.store.read() and plain["id"] in env.store.read()


def test_sweep_uses_the_chats_keep_time(env):
    """todo qfg2: a chat kept for a set time is erased after that idle time, not after the 30 min backup;
    the keep time can be changed later and the timer counts from the last activity."""
    from magictodo import chat
    now = dt.datetime.now().astimezone()
    leave = incognito(env)
    hour = incognito(env, keep_min=60)
    assert hour["chat"]["keep_min"] == 60 and "keep_min" not in leave["chat"]
    assert chat.sweep(env.store, now=now + dt.timedelta(minutes=45)) == [leave["id"]]
    assert chat.sweep(env.store, now=now + dt.timedelta(minutes=59)) == []
    chat.set_keep(env.store, hour["id"], 1440)
    assert env.store.read()[hour["id"]]["chat"]["keep_min"] == 1440
    assert chat.sweep(env.store, now=now + dt.timedelta(minutes=90)) == []
    chat.set_keep(env.store, hour["id"], "leave")
    assert "keep_min" not in env.store.read()[hour["id"]]["chat"]
    assert chat.sweep(env.store, now=now + dt.timedelta(minutes=31)) == [hour["id"]]
    plain = make_chat(env, "plain")
    with pytest.raises(TodoError):
        chat.set_keep(env.store, plain["id"], 60)
    with pytest.raises(TodoError):
        chat.check_keep("soon")


def test_chat_files_hold_the_first_turn_and_reach_the_prompts(env):
    """todo ge9a: files Alex sends with a chat message. A new chat with files is made held (no run
    while they upload), released with their ids, and both prompts list the files' paths."""
    import datetime as dt
    from magictodo import attachments, chat
    env.mp.setenv("FAKE_MODE", "chat")
    env.mp.setenv("FAKE_REPLY_MODE", "chat")
    t = make_chat(env, "what is in this photo?", hold=True)
    assert t["chat"] == {"about": None, "hold": True} and chat.held(t)
    dispatch.poll()
    assert env.launched == []                                   # held: the file is still on its way
    src = env.tmp / "pic.jpg"
    src.write_bytes(b"jpeg")
    a = attachments.add_file(env.store, t["id"], src)
    other = add(env.store, "ZZ test other")
    b = attachments.add_file(env.store, other["id"], src)
    with pytest.raises(TodoError):
        chat.release(env.store, t["id"], [b["id"]])             # not this chat's file
    chat.release(env.store, t["id"], [a["id"]])
    got = env.store.read()[t["id"]]
    assert got["chat"] == {"about": None, "files": [a["id"]]} and not chat.held(got)
    dispatch.poll()
    key = f"{t['id']}@new"
    assert env.launched == [key]
    prompt = (env.tmp / "fake.args").read_text().split("\0")[1]
    assert prompt.rstrip().endswith(a["target"]) and "what is in this photo?\n\nHe attached these files" in prompt
    c = attachments.add_file(env.store, t["id"], src)
    dispatch.queue_reply(env.store, t["id"], "and this one?", [c["id"]])
    assert [s for s in env.store.steps(task=t["id"]) if s["kind"] == "message"][0]["data"]["files"] == [c["id"]]
    dispatch.poll()
    reply = (env.tmp / "fake.args.reply").read_text().split("\0")[1]
    assert reply.startswith("and this one?\n\nHe attached") and reply.rstrip().endswith(c["target"])
    # a held chat whose upload died starts anyway after HOLD_MAX
    late = make_chat(env, "ZZ test stuck", hold=True)
    assert not chat.held(late, dt.datetime.now() + chat.HOLD_MAX)


WATCH = "adb-66301WRDTL5081-a1b2c3._adb-tls-connect._tcp device product:wisteria_lte model:Pixel_Watch_5 device:wisteria_lte\n"
OLD_WATCH = "adb-68141WRDQL709S-00yDsv._adb-tls-connect._tcp device product:godric_lte model:Pixel_Watch_5 device:godric_lte\n"
PHONE = "adb-39151FDJH00E6S-7xWNGV._adb-tls-connect._tcp device product:shiba model:Pixel_8 device:shiba\n"


def test_device_tag_holds_the_task_until_the_device_is_on_adb(env):
    env.mp.setenv("MAGICTODO_ADB_DEVICES", "List of devices attached\n")
    env.launch.hold = True
    t = add(env.store, "Install on watch", assignee="claude", tags=["needs-watch"])
    dispatch.poll()
    assert f"{t['id']}@new" not in env.launched
    why = dispatch.wait_reasons(env.store)
    assert why[t["id"]] == "Waiting for the watch on wireless debugging (adb)"
    env.mp.setenv("MAGICTODO_ADB_DEVICES", "List of devices attached\n" + WATCH)
    assert t["id"] not in dispatch.wait_reasons(env.store) or "adb" not in dispatch.wait_reasons(env.store)[t["id"]]
    dispatch.poll()
    assert f"{t['id']}@new" in env.launched


def test_device_tag_is_inherited_and_both_devices_are_needed(env):
    env.mp.setenv("MAGICTODO_ADB_DEVICES", WATCH)
    env.launch.hold = True
    par = add(env.store, "Parent", tags=["needs-watch", "needs-phone"])
    t = add(env.store, "Child", assignee="claude", parent=par["id"])
    dispatch.poll()
    assert f"{t['id']}@new" not in env.launched
    assert dispatch.wait_reasons(env.store)[t["id"]] == "Waiting for the phone on wireless debugging (adb) and unused for 2 min"
    env.mp.setenv("MAGICTODO_ADB_DEVICES", WATCH + PHONE)
    dispatch.poll()
    assert f"{t['id']}@new" in env.launched


def test_adb_is_only_asked_when_a_task_needs_a_device(env):
    def boom():
        raise AssertionError("adb was called")
    env.mp.setattr(dispatch.devices, "on_adb", boom)
    env.launch.hold = True
    t = add(env.store, "Plain job", assignee="claude")
    dispatch.poll()
    dispatch.wait_reasons(env.store)
    assert f"{t['id']}@new" in env.launched


def test_device_labels():
    from magictodo import devices
    assert devices.label({"watch"}) == "the watch"
    assert devices.label({"watch", "phone"}) == "the phone and watch"
    assert devices.parse("x device model:Pixel_8\ny offline model:Pixel_Watch_5\n") == {"phone"}
    # only Alex's current watch counts, not the old one left on adb (todo 1tj9)
    assert devices.parse(OLD_WATCH) == set()
    assert devices.parse("192.168.1.177:40123 device product:wisteria_lte model:Pixel_Watch_5\n") == {"watch"}


def test_phone_counts_only_when_phone_guard_says_idle(tmp_path, monkeypatch):
    from magictodo import devices
    monkeypatch.setattr(devices, "PHONE_GUARD", tmp_path / "missing")
    assert devices.phone_idle()   # not installed: no gate
    for rc, idle in ((0, True), (1, False), (2, False)):
        g = tmp_path / f"guard{rc}"
        g.write_text(f"#!/bin/sh\nexit {rc}\n")
        g.chmod(0o755)
        monkeypatch.setattr(devices, "PHONE_GUARD", g)
        assert devices.phone_idle() is idle


# --- several jobs in one project: Sapling shares (share.py, docs/parallel-jobs.md) ---------

REAL_LAUNCH = dispatch.launch   # the env fixture replaces it; a test that starts a real runner wants it back

def sl(cwd, *args):
    return subprocess.run(["sl", *args], cwd=str(cwd), capture_output=True, text=True, check=True).stdout


def mkrepo(path, parallel=True):
    path.mkdir(parents=True)
    sl(path, "init", "-q")
    (path / "a.txt").write_text("a\n")
    (path / "b.txt").write_text("b\n")
    (path / "sub").mkdir()
    (path / "sub" / "c.txt").write_text("c\n")
    if parallel:
        (path / ".todo-parallel.json").write_text(json.dumps({"max": 2, "env": {"MTD_X": "{task}"}}))
    sl(path, "add", "-q", ".")
    sl(path, "commit", "-qm", "base")
    return path


@pytest.fixture
def shares(env, monkeypatch):
    """env, with launches held and their environments recorded."""
    from magictodo import share
    share.repo_root.cache_clear()
    monkeypatch.setattr(share, "LIFE", env.tmp)
    envs = {}

    def fake_launch(key, cwd, cfg, mode="_run", env=None):
        envs[key] = (cwd, env)
    monkeypatch.setattr(dispatch, "launch", fake_launch)
    monkeypatch.setattr(dispatch, "unit_active", lambda unit=None: True)
    env.envs = envs
    return env


def test_busy_opted_in_project_runs_the_next_job_in_a_share(shares):
    from magictodo import share
    repo = mkrepo(shares.tmp / "proj")
    one = add(shares.store, "One", assignee="claude", assignee_cwd=str(repo))
    two = add(shares.store, "Two", assignee="claude", assignee_cwd=str(repo / "sub"))
    three = add(shares.store, "Three", assignee="claude", assignee_cwd=str(repo))
    dispatch.poll()
    rs = list(runs(shares).values())
    assert len(rs) == 2   # max 2: the third waits
    [m] = [r for r in rs if "share" not in r]
    [r2] = [r for r in rs if "share" in r]
    tid = r2["task"]
    sub = "sub" if tid == two["id"] else ""
    assert m["cwd"] == str(repo) + ("/sub" if m["task"] == two["id"] else "")
    sh = share.share_dir(repo, tid)
    assert r2["share"] == str(sh) and r2["root"] == str(repo) and r2["cwd"] == str(sh / sub)
    assert (sh / ".sl").is_dir() and (sh / "sub" / "c.txt").read_text() == "c\n"
    cwd, env = shares.envs[f"{tid}@new"]
    assert env["MTD_SHARE"] == str(sh) and env["MAGICTODO_MAIN"] == str(repo) and env["MTD_X"] == tid
    assert "cd \"%s\"" % repo in (share.shim_dir(repo) / "pb").read_text()
    assert shares.envs[f"{m['task']}@new"][1] is None
    why = dispatch.wait_reasons(shares.store)
    [waiting] = {one["id"], two["id"], three["id"]} - {r["task"] for r in rs}
    assert why[waiting] == "Project busy: 2 of 2 jobs running"
    assert "separate working copy" in dispatch.Tasks().prepare(shares.store, r2, dispatch.config())[0]


def test_share_config_pythonpath_reaches_claude_not_the_runner(tmp_path, monkeypatch):
    """A .todo-parallel.json PYTHONPATH (an editable venv's own source) is what claude gets; the
    runner unit keeps magic-todo's, and a config without one gives claude the share root."""
    from magictodo import share
    sh = tmp_path / "share"
    for cfg, want in (({"env": {"PYTHONPATH": "{share}/src"}}, f"{sh}/src"), ({}, str(sh))):
        monkeypatch.setattr(share, "settings", lambda root, c=cfg: c)
        monkeypatch.setattr(share, "shim_dir", lambda root: tmp_path / "_bin")
        env = share.run_env(tmp_path / "main", sh, "t1")
        assert runner.unit_env(env)["PYTHONPATH"] == str(runner.PROJECT_ROOT)
        for k, v in env.items():
            monkeypatch.setenv(k, v)
        if not cfg:
            monkeypatch.delenv("MTD_SHARE_PYTHONPATH", raising=False)
        got = runner.claude_env()
        assert got["PYTHONPATH"] == want and "MTD_SHARE_PYTHONPATH" not in got


def test_share_links_and_copies_stay_out_of_sl_status(shares):
    from magictodo import share
    repo = mkrepo(shares.tmp / "proj")
    (repo / ".gitignore").write_text("venv/\nlocal.properties\n")
    (repo / ".todo-parallel.json").write_text(json.dumps(
        {"max": 2, "links": ["venv"], "copies": ["local.properties"]}))
    sl(repo, "add", "-q", ".")
    sl(repo, "commit", "-qm", "opt in")
    (repo / "venv").mkdir()
    (repo / "local.properties").write_text("sdk.dir=/x\n")
    sh = share.ensure(repo, "t1")
    assert (sh / "venv").is_symlink() and (sh / "local.properties").read_text() == "sdk.dir=/x\n"
    assert sl(sh, "status") == ""
    share.ensure(repo, "t1")   # again: the config line is not repeated
    assert (sh / ".sl" / "config").read_text().count("ignore.share") == 1


def test_a_real_run_in_a_share_finds_its_run_and_finishes(shares, monkeypatch):
    """chat wq17, 2026-11-18: every run started in a share died at once with KeyError '<id>@new' in
    runner.run(). Its unit started in the share, so `python -m magictodo.dispatch` imported the share's
    own magictodo, which took the live data dir for some other one and opened another store. Here the
    real launch() and the real runner process run (not systemd: the same command line, folder and
    environment), with a share whose magictodo/ refuses to be imported."""
    from magictodo import runner
    repo = shares.tmp / "proj"
    mkrepo(repo)
    (repo / "magictodo").mkdir()
    (repo / "magictodo" / "__init__.py").write_text('raise ImportError("imported the share\'s magictodo")\n')
    sl(repo, "add", "-q", "magictodo")
    sl(repo, "commit", "-qm", "a magictodo of its own")
    held, ran = [], []

    def start_unit(unit, cwd, max_runtime, module_args, env=None):
        if not (env or {}).get("MTD_SHARE"):
            held.append(unit)                       # the main-folder job: keep it running
            return
        e = {**runner.unit_env(env), "MAGICTODO_CLAUDE": os.environ["MAGICTODO_CLAUDE"],
             "MAGICTODO_DISPATCH_CONFIG": os.environ["MAGICTODO_DISPATCH_CONFIG"],
             "FAKE_LOG": os.environ["FAKE_LOG"], "FAKE_MODE": "done", "TODO_BIN": os.environ["TODO_BIN"],
             "MAGICTODO_HA_URL": "http://127.0.0.1:9", "MAGICTODO_HA_TOKEN": str(shares.tmp / "no-token")}
        ran.append(subprocess.run([str(runner.PYTHON), "-m", *module_args], cwd=str(cwd), env=e,
                                  capture_output=True, text=True, timeout=120))
    monkeypatch.setattr(dispatch, "launch", REAL_LAUNCH)
    monkeypatch.setattr(runner, "start_unit", start_unit)
    add(shares.store, "One", assignee="claude", assignee_cwd=str(repo))
    add(shares.store, "Two", assignee="claude", assignee_cwd=str(repo))
    dispatch.poll()
    assert len(held) == 1 and len(ran) == 1
    p = ran[0]
    assert p.returncode == 0 and "KeyError" not in p.stderr and "ImportError" not in p.stderr, p.stderr
    r = next(r for r in runs(shares).values() if r.get("share"))
    assert r["status"] == "done" and r["attempts"] == 1, r
    assert shares.store.read()[r["task"]]["status"] == "done"
    assert (Path(r["share"]) / "ok.txt").exists() and not (repo / "ok.txt").exists()   # claude worked in the share


def test_pb_shim_never_calls_itself(shares, monkeypatch):
    """MTD-zcys34 aside: with no pb on the dispatcher's PATH the shim used to exec a bare `pb`, which is
    itself (its dir is first on a share run's PATH): every `pb` in a share hung forever."""
    from magictodo import runner, share
    repo = mkrepo(shares.tmp / "proj")
    d = share.shim_dir(repo)
    sh = share.ensure(repo, "t1")                   # needs sl on PATH, so before PATH is cut down
    repo2 = mkrepo(shares.tmp / "proj2")
    share.ensure(repo2, "t1")
    monkeypatch.setattr(runner, "RUN_PATH", "/nonexistent")
    monkeypatch.setenv("PATH", str(d))
    with pytest.raises(share.ShareError):           # no real pb anywhere: refuse, never a self-calling shim
        share._pb_shim(repo)
    other = shares.tmp / "realbin"
    other.mkdir()
    (other / "pb").write_text('#!/bin/sh\necho "real pb in $(pwd): $*"\n')
    (other / "pb").chmod(0o755)
    monkeypatch.setattr(runner, "RUN_PATH", str(other))   # the dispatcher's PATH lacks pb; RUN_PATH has it
    share._pb_shim(repo)
    out = subprocess.run([str(d / "pb"), "show", "X-1"], env={"PATH": f"{d}:{other}"}, cwd=str(sh),
                         capture_output=True, text=True, timeout=10)
    assert out.stdout.strip() == f"real pb in {repo}: show X-1", out
    # nor another project's shim (made from a share session, whose PATH starts with its own _bin)
    monkeypatch.setenv("PATH", f"{d}:{other}")
    share._pb_shim(repo2)
    assert str(d) not in (share.shim_dir(repo2) / "pb").read_text()


def test_pb_shim_goes_to_main_only_from_inside_a_share(shares, monkeypatch):
    """MTD-c1napy: the shim cd'd to the main copy for every call, so a pb made for another folder (a
    test's temp project) from a share job wrote the real .pebble. Now: from inside one of the
    project's shares (any subfolder) pb runs in the main copy; from anywhere else, where it was called."""
    from magictodo import runner, share
    repo = mkrepo(shares.tmp / "proj with \"odd\" $chars")
    real = shares.tmp / "realbin"
    real.mkdir()
    (real / "pb").write_text('#!/bin/sh\necho "$(pwd -P)"\n')
    (real / "pb").chmod(0o755)
    monkeypatch.setattr(runner, "RUN_PATH", str(real))
    monkeypatch.setenv("PATH", f"{real}:/usr/bin:/bin")   # the fake pb, not the one installed here
    a, b = share.ensure(repo, "t1"), share.ensure(repo, "t2")
    pb = share.shim_dir(repo) / "pb"
    elsewhere = shares.tmp / "other-project"
    (elsewhere / "deep").mkdir(parents=True)
    near = share.shares_root() / (share.project_key(repo) + "-x")   # a sibling whose name starts the same
    near.mkdir(parents=True)

    def where(cwd):
        p = subprocess.run([str(pb), "list"], cwd=str(cwd), env={"PATH": f"{pb.parent}:{real}:/usr/bin:/bin"},
                           capture_output=True, text=True, timeout=10)
        assert p.returncode == 0, p.stderr
        return Path(p.stdout.strip())
    main = repo.resolve()
    assert where(a) == main and where(b / "sub") == main / "sub"   # a subfolder's own .pebble (MTD-qnvq1a)
    (b / "new-dir").mkdir()
    assert where(b / "new-dir") == main   # not in the main copy (yet): its root
    assert where(elsewhere) == elsewhere.resolve() and where(elsewhere / "deep") == (elsewhere / "deep").resolve()
    assert where(near) == near.resolve() and where(repo / "sub") == (repo / "sub").resolve()


def test_busy_project_without_opt_in_waits_by_repo_root(shares):
    repo = mkrepo(shares.tmp / "proj", parallel=False)
    one = add(shares.store, "One", assignee="claude", assignee_cwd=str(repo))
    two = add(shares.store, "Two", assignee="claude", assignee_cwd=str(repo / "sub"))   # same repo, subfolder
    dispatch.poll()
    [r] = runs(shares).values()
    other = two if r["task"] == one["id"] else one
    assert dispatch.wait_reasons(shares.store)[other["id"]].startswith(f"Same folder as “{r['title']}”")


def test_device_tasks_never_go_to_a_share(shares):
    from magictodo import devices
    repo = mkrepo(shares.tmp / "proj")
    t = add(shares.store, "Install on watch", assignee="claude", assignee_cwd=str(repo))
    tasks = shares.store.read()
    main, count = {str(repo): "One"}, {str(repo): 1}
    assert dispatch.place(tasks, t, None, main, count)[0] == "share"
    shares.mp.setattr(devices, "needs", lambda tasks, tid: {"watch"})
    where = dispatch.place(tasks, t, None, main, count)
    assert where[0] == "wait" and "main folder" in where[1]


def finish(env, tid, status="done"):
    with dispatch.state_lock(env.store) as box:
        for r in box["state"]["runs"].values():
            if r["task"] == tid:
                r.update(status=status, finished=dt.datetime.now().isoformat(timespec="seconds"))


def test_share_commits_land_on_the_main_copy(shares):
    repo = mkrepo(shares.tmp / "proj")
    add(shares.store, "One", assignee="claude", assignee_cwd=str(repo))
    two = add(shares.store, "Two", assignee="claude", assignee_cwd=str(repo))
    dispatch.poll()
    two = next(r for r in runs(shares).values() if r.get("share"))
    sh, two = two["share"], {"id": two["task"]}
    (Path(sh) / "new.txt").write_text("from the share\n")
    sl(sh, "add", "-q", "new.txt")
    sl(sh, "commit", "-qm", "job work")
    (repo / "a.txt").write_text("a\nmain\n")   # the main job commits meanwhile...
    sl(repo, "commit", "-qm", "main work")
    (repo / "b.txt").write_text("b\ndirty\n")   # ...and has an unrelated uncommitted edit
    assert dispatch.land_shares(shares.store) == []   # still running: not yet
    finish(shares, two["id"])
    [(key, res)] = dispatch.land_shares(shares.store)
    assert res["status"] == "landed", res
    assert (repo / "new.txt").read_text() == "from the share\n" and (repo / "b.txt").read_text() == "b\ndirty\n"
    assert sl(repo, "log", "-r", ".", "-T", "{desc}") == "job work"
    assert "main work" in sl(repo, "log", "-r", "::.", "-T", "{desc}\n")
    assert runs(shares)[key]["land"]["status"] == "landed"
    [job] = shares.store.states()[str(repo)]["pending"]   # the project's State doc is queued (projstate.py)
    assert job["run"] == key and any("job work" in c for c in job["commits"])
    assert dispatch.land_shares(shares.store) == []   # nothing again until the share moves


def test_conflicting_share_commits_ask_the_session_to_rebase(shares):
    repo = mkrepo(shares.tmp / "proj")
    add(shares.store, "One", assignee="claude", assignee_cwd=str(repo))
    two = add(shares.store, "Two", assignee="claude", assignee_cwd=str(repo))
    dispatch.poll()
    two = next(r for r in runs(shares).values() if r.get("share"))
    sh, two = two["share"], {"id": two["task"]}
    (Path(sh) / "a.txt").write_text("share version\n")
    sl(sh, "commit", "-qm", "job edit")
    (repo / "a.txt").write_text("main version\n")
    sl(repo, "commit", "-qm", "main edit")
    with dispatch.state_lock(shares.store) as box:   # the run has a session to reply to
        for r in box["state"]["runs"].values():
            if r["task"] == two["id"]:
                r["session_id"] = "s1"
    finish(shares, two["id"])
    [(key, res)] = dispatch.land_shares(shares.store)
    assert res["status"] == "conflict" and res["files"] == ["a.txt"]
    assert (repo / "a.txt").read_text() == "main version\n" and not sl(sh, "status", "-mard")
    r = runs(shares)[key]
    assert r["replies"][-1]["status"] == "queued" and "sl rebase" in r["replies"][-1]["text"]



def hooked_share_run(shares, hook, cfg=None):
    """A repo whose main `.sl/config` has a pretxncommit hook, and a finished share run with one commit
    on it while main moved on (so landing rebases)."""
    from magictodo import share
    repo = mkrepo(shares.tmp / "proj")
    if cfg:
        (repo / ".todo-parallel.json").write_text(json.dumps(cfg))
        sl(repo, "commit", "-qm", "cfg")
    add(shares.store, "One", assignee="claude", assignee_cwd=str(repo))
    two = add(shares.store, "Two", assignee="claude", assignee_cwd=str(repo))
    dispatch.poll()
    run = next(r for r in runs(shares).values() if r.get("share"))
    sh = Path(run["share"])
    (repo / ".sl" / "config").write_text(f"[hooks]\npretxncommit.t = {hook}\n")
    share.ensure(repo, sh.name)   # the next ensure (any poll) picks the main config up
    (sh / "new.txt").write_text("job\n")
    sl(sh, "add", "-q", "new.txt")
    subprocess.run(["sl", "commit", "-qm", "job work"], cwd=sh, check=True, capture_output=True,
                   env={**os.environ, "MTD_X": "main"})   # the session's commit passed the hook
    (repo / "a.txt").write_text("a\nmain\n")
    subprocess.run(["sl", "commit", "-qm", "main work"], cwd=repo, check=True, capture_output=True,
                   env={**os.environ, "MTD_X": "main"})
    with dispatch.state_lock(shares.store) as box:   # the run has a session to reply to
        for r in box["state"]["runs"].values():
            if r["task"] == run["task"]:
                r["session_id"] = "s1"
    finish(shares, run["task"])
    return repo, sh


def test_share_runs_the_main_copys_commit_hooks(shares):
    """MTD-qnvq1a: a share has its own .sl/config, so beancount's commit gate never ran in one."""
    from magictodo import share
    repo = mkrepo(shares.tmp / "proj")
    (repo / ".sl" / "config").write_text("[hooks]\nprecommit.no = false\n")
    sh = share.ensure(repo, "t1")
    share.ensure(repo, "t1")
    assert (sh / ".sl" / "config").read_text().count("%include") == 1
    (sh / "a.txt").write_text("changed\n")
    p = subprocess.run(["sl", "commit", "-qm", "x"], cwd=sh, capture_output=True, text=True)
    assert p.returncode and "precommit.no hook" in p.stderr


def test_landing_rebase_runs_hooks_with_the_shares_env(shares):
    """The landing's rebase fires the hooks on each rebased commit, with the run env the session had."""
    repo, sh = hooked_share_run(shares, 'test -n "$MTD_X"')
    [(key, res)] = dispatch.land_shares(shares.store)
    assert res["status"] == "landed", res
    assert (repo / "new.txt").read_text() == "job\n"


def test_landing_rebase_refused_by_a_hook_asks_the_session(shares):
    repo, sh = hooked_share_run(shares, 'test "$MTD_X" = main')
    [(key, res)] = dispatch.land_shares(shares.store)
    assert res["status"] == "conflict" and res["files"] == [] and "pretxncommit.t" in res["why"]
    assert not (repo / "new.txt").exists() and sl(sh, "log", "-r", ".", "-T", "{desc}") == "job work"
    text = runs(shares)[key]["replies"][-1]["text"]
    assert "failed" in text and "sl rebase -d" in text and "don't skip the hook" in text


def test_landing_rebase_over_land_timeout_is_killed_and_handed_to_the_session(shares):
    repo, sh = hooked_share_run(shares, 'test "$MTD_X" = main || sleep 30',
                                cfg={"max": 2, "env": {"MTD_X": "{task}"}, "land_timeout": 2})
    t0 = time.monotonic()
    [(key, res)] = dispatch.land_shares(shares.store)
    assert time.monotonic() - t0 < 25
    assert res["status"] == "conflict" and "took over 2s" in res["why"], res
    assert not (repo / "new.txt").exists() and sl(sh, "log", "-r", ".", "-T", "{desc}") == "job work"
    assert not sl(sh, "status", "-mard")


BUILD = ("mkdir -p w/dist && cat w/src/*.ts > w/dist/app.js && echo \"$MTD_BUILT_IN\" > w/dist/where.txt"
         " && test ! -e w/src/broken.ts")


def built_repo(shares, build=BUILD):
    """A repo whose w/dist/ is built from w/src/ (MTD-0ftmgt), and a share run on it."""
    repo = mkrepo(shares.tmp / "proj")
    (repo / "w" / "src").mkdir(parents=True)
    (repo / "w" / "src" / "a.ts").write_text("a\n")
    cfg = {"max": 2, "built": [{"output": "w/dist/", "inputs": ["w/src/"], "cmd": build,
                                 "env": {"MTD_BUILT_IN": "built-{task}"}}]}
    (repo / ".todo-parallel.json").write_text(json.dumps(cfg))
    subprocess.run(build, shell=True, cwd=repo, check=True)
    sl(repo, "addremove", "-q")
    sl(repo, "commit", "-qm", "web base")
    add(shares.store, "One", assignee="claude", assignee_cwd=str(repo))
    add(shares.store, "Two", assignee="claude", assignee_cwd=str(repo))
    dispatch.poll()
    key, run = next((k, r) for k, r in runs(shares).items() if r.get("share"))
    with dispatch.state_lock(shares.store) as box:   # the run has a session to reply to
        box["state"]["runs"][key]["session_id"] = "s1"
    return repo, Path(run["share"]), run["task"]


def edit_and_build(path, name, text, msg):
    (path / "w" / "src" / name).write_text(text)
    subprocess.run(BUILD, shell=True, cwd=path, check=True)
    sl(path, "addremove", "-q")
    sl(path, "commit", "-qm", msg)


def test_conflict_only_in_built_files_is_rebuilt_and_lands(shares):
    """MTD-0ftmgt: two jobs changing web2/src always conflict in web2/dist; the land rebuilds it."""
    repo, sh, tid = built_repo(shares)
    edit_and_build(sh, "b.ts", "b\n", "job: add b")
    (sh / "leftover.txt").write_text("uncommitted\n")   # shelved around the land, not built from
    sl(sh, "add", "-q", "leftover.txt")
    edit_and_build(repo, "a.ts", "a2\n", "main: change a")
    finish(shares, tid)
    [(key, res)] = dispatch.land_shares(shares.store)
    assert res["status"] == "landed", res
    assert res["rebuilt"] == ["w/dist/"]
    assert (repo / "w" / "dist" / "app.js").read_text() == "a2\nb\n"   # both sides' sources
    assert (repo / "w" / "dist" / "where.txt").read_text() == f"built-{sh.name}\n"
    assert sl(repo, "log", "-r", ".", "-T", "{desc}") == "job: add b"
    assert not sl(repo, "status", "-mard")
    assert (sh / "leftover.txt").read_text() == "uncommitted\n"
    assert not runs(shares)[key].get("replies")


def test_clean_rebase_still_rebuilds_built_files_from_both_sides(shares):
    """Sources from both sides merge cleanly, but the job's dist was built without main's change."""
    build = BUILD.replace("cat w/src/*.ts > w/dist/app.js", "for f in w/src/*.ts; do cp $f w/dist/$(basename $f).js; done"
                          " && ls w/src | wc -l > w/dist/count")
    repo, sh, tid = built_repo(shares, build)
    for path, name, msg in ((sh, "b.ts", "job: add b"), (repo, "c.ts", "main: add c")):
        (path / "w" / "src" / name).write_text(name + "\n")
        subprocess.run(build, shell=True, cwd=path, check=True)
        sl(path, "addremove", "-q")
        sl(path, "commit", "-qm", msg)
    finish(shares, tid)
    [(key, res)] = dispatch.land_shares(shares.store)
    assert res["status"] == "landed", res
    assert (repo / "w" / "dist" / "count").read_text().strip() == "3"


def test_built_files_conflict_whose_rebuild_fails_asks_the_session(shares):
    repo, sh, tid = built_repo(shares)
    edit_and_build(sh, "b.ts", "b\n", "job: add b")
    (sh / "w" / "src" / "broken.ts").write_text("x\n")   # the build fails on the merged tree
    sl(sh, "add", "-q", "w/src/broken.ts")
    sl(sh, "amend", "-q")
    edit_and_build(repo, "a.ts", "a2\n", "main: change a")
    before = sl(repo, "whereami")
    finish(shares, tid)
    [(key, res)] = dispatch.land_shares(shares.store)
    assert res["status"] == "conflict" and res["build"], res
    assert sl(repo, "whereami") == before and not sl(sh, "status", "-mard")
    r = runs(shares)[key]
    assert r["replies"][-1]["status"] == "queued" and "failed" in r["replies"][-1]["text"]


def test_land_waits_on_uncommitted_main_files(shares):
    repo = mkrepo(shares.tmp / "proj")
    add(shares.store, "One", assignee="claude", assignee_cwd=str(repo))
    two = add(shares.store, "Two", assignee="claude", assignee_cwd=str(repo))
    dispatch.poll()
    two = next(r for r in runs(shares).values() if r.get("share"))
    sh, two = two["share"], {"id": two["task"]}
    (Path(sh) / "b.txt").write_text("b from share\n")
    sl(sh, "commit", "-qm", "job edit")
    (repo / "b.txt").write_text("b uncommitted in main\n")
    finish(shares, two["id"])
    [(key, res)] = dispatch.land_shares(shares.store)
    assert res["status"] == "waiting" and res["files"] == ["b.txt"]
    assert (repo / "b.txt").read_text() == "b uncommitted in main\n"
    sl(repo, "revert", "-q", "b.txt")
    [(key, res)] = dispatch.land_shares(shares.store)   # retried next poll
    assert res["status"] == "landed" and (repo / "b.txt").read_text() == "b from share\n"


def test_todo_again_restarts_an_open_task_whose_run_gave_up(env):
    """chat wq17: a task still assigned to claude whose run was handed back (here: after the share
    KeyError deaths, once Alex's tag was dropped) did not run again on `todo again`: it only re-armed done
    tasks, and the dispatcher starts a new cycle only on a new assignment to claude."""
    from magictodo import actions
    t = add(env.store, "Fix router", assignee="claude")
    key = f"{t['id']}@new"
    env.launch.hold = True
    dispatch.poll()
    with dispatch.state_lock(env.store) as box:
        r = box["state"]["runs"][key]
        r.update(status="handed_back", attempts=5, handed_back_seq=r.get("seq"))
    dispatch.poll()
    assert env.launched == [key]                      # given up: not retried on its own
    actions.run_again(env.store, "test", t["id"])
    env.launch.hold = False
    dispatch.poll()
    assert env.launched == [key, key]
    assert env.store.runs()[key]["attempts"] == 1 and env.store.read()[t["id"]]["status"] == "done"


def test_a_death_before_claude_starts_is_the_dispatchers_fault(env):
    """chat 6dbs: share runs died in runner.run() before claude started, and each death used an attempt
    and relaunched at once, so 5 went in 2 minutes and the job was handed back to Alex. Now: no attempt,
    a growing wait between tries, never handed back for it, and the step says whose fault it is."""
    env.mp.setattr(runner, "unit_tail", lambda unit: "KeyError: 'x@new'")
    t = add(env.store, "Fix router", assignee="claude")
    key = f"{t['id']}@new"
    env.launch.hold = "early"
    dispatch.poll()
    for n in range(1, 8):                             # more faults than max_attempts (3)
        dispatch.poll()                               # sees the unit gone: a launch fault
        r = env.store.runs()[key]
        assert r["status"] == "interrupted" and r["launch_fault"] and r["launch_faults"] == n
        assert r["attempts"] == 1 and "KeyError" in r["error"]
        assert len(env.launched) == n                 # not relaunched within seconds
        assert dispatch.wait_reasons(env.store)[t["id"]].startswith("Could not start (the dispatcher's fault")
        wait = dt.datetime.fromisoformat(r["retry_at"]) - dt.datetime.now()
        assert dt.timedelta(minutes=min(30, 2 ** (n - 1)) - 1) < wait <= dt.timedelta(minutes=min(30, 2 ** (n - 1)))
        with dispatch.state_lock(env.store) as box:   # the backoff is over
            box["state"]["runs"][key]["retry_at"] = "2000-01-01T00:00:00"
        dispatch.poll()                               # relaunched (and dies again: hold is still "early")
        assert len(env.launched) == n + 1
    got = env.store.read()[t["id"]]
    assert got["assignee"] == "claude" and "needs-alex" not in got["tags"]
    steps = [s for s in env.store.steps(task=t["id"]) if s["kind"] == "error"]
    assert "the dispatcher's fault" in steps[-1]["summary"]
    dispatch.poll()                                   # the 8th fault
    with dispatch.state_lock(env.store) as box:
        box["state"]["runs"][key]["retry_at"] = "2000-01-01T00:00:00"
    env.launch.hold = False                           # fixed: claude runs, on attempt 1
    dispatch.poll()
    r = env.store.runs()[key]
    assert r["status"] == "done" and r["attempts"] == 1 and r["claude_started"]
    assert env.store.read()[t["id"]]["status"] == "done"


def test_a_held_run_that_dies_after_claude_started_still_uses_an_attempt(env):
    t = add(env.store, "Fix router", assignee="claude")
    env.launch.hold = True                            # claude started, then the unit died
    dispatch.poll()
    dispatch.poll()                                   # interrupted, and relaunched at once as before
    r = env.store.runs()[f"{t['id']}@new"]
    assert r["status"] == "running" and r["attempts"] == 2 and not r.get("launch_fault")
    assert len(env.launched) == 2


def test_launch_faults_raise_one_alert_for_the_dispatcher(env):
    env.mp.setattr(runner, "unit_tail", lambda unit: "KeyError: 'x@new'")
    (env.tmp / "dispatch.json").write_text(json.dumps({"max_parallel": 5}))
    ts = [add(env.store, f"Job {i}", assignee="claude", assignee_cwd=str(env.tmp / f"p{i}")) for i in range(4)]
    env.launch.hold = "early"
    dispatch.poll()
    assert len(env.launched) == 4
    env.notes.clear()
    dispatch.poll()                                   # all four die before claude
    alerts = [n for n in env.notes if "dispatcher" in n[0]]
    assert len(alerts) == 1 and len(env.notes) == 1   # one for the dispatcher, none per job
    assert "3 runs died before claude started" in alerts[0][1] and "KeyError" in alerts[0][1]
    assert sum(t["id"] in alerts[0][1] for t in ts) == 3   # sent on the third
    with dispatch.state_lock(env.store) as box:
        for r in box["state"]["runs"].values():
            r["retry_at"] = "2000-01-01T00:00:00"
    dispatch.poll()
    dispatch.poll()                                   # four more faults within the hour: no second alert
    assert len(env.notes) == 1
# --- a live run read as gone (todo s4v6) ---------------------------------------------

def test_live_run_read_as_gone_is_adopted_not_relaunched(env):
    """One unit check said the run's unit was gone (a user-bus hiccup) while it was working; the
    next check sees it up. The run is taken back as running: no relaunch, no attempt used, and its
    result is recorded as usual when it ends."""
    env.launch.hold = True
    t = add(env.store, "Long job", assignee="claude")
    dispatch.poll()
    key = f"{t['id']}@new"
    answers = iter([False])                           # the misread, then the unit is up again
    env.mp.setattr(dispatch, "unit_active", lambda unit=None: next(answers, True))
    dispatch.poll()
    r = runs(env)[key]
    assert len(env.launched) == 1 and r["status"] == "running" and r["attempts"] == 1
    assert len(r["starts"]) == 1 and "reboot_interrupted" not in r
    assert any(s["data"].get("adopted") for s in env.store.steps(t["id"]))
    dispatch.poll()                                   # still up: nothing new
    assert len(env.launched) == 1
    env.launch.hold = False
    dispatch.run(key)                                 # it ends: recorded normally
    assert runs(env)[key]["status"] == "done"


def test_launch_failure_waits_and_unit_still_up_uses_no_attempt(env):
    """A launch that fails is retried after the backoff, not on the next poll seconds later; when
    it failed because the unit already exists and is running, no attempt is used."""
    import subprocess

    def boom(key, cwd, cfg, mode="_run", env=None):
        env_.launched.append(key)
        raise subprocess.CalledProcessError(1, ["systemd-run"])
    env_ = env
    env.mp.setattr(dispatch, "launch", boom)
    t = add(env.store, "Job", assignee="claude")
    key = f"{t['id']}@new"
    for _ in range(4):
        dispatch.poll()
    r = runs(env)[key]
    assert len(env.launched) == 1 and r["status"] == "failed" and r.get("finished")
    assert r["attempts"] == 1 and env.store.read()[t["id"]]["assignee"] == "claude"

    t2 = add(env.store, "Other", assignee="claude")
    env.mp.setattr(dispatch, "unit_active", lambda unit=None: unit == dispatch.unit_name(f"{t2['id']}@new"))
    dispatch.poll()
    r2 = runs(env)[f"{t2['id']}@new"]
    assert r2["status"] == "failed" and r2["attempts"] == 0 and "still running" in r2["error"]


@pytest.mark.parametrize("rc,out,alive", [(0, "active\n", True), (0, "inactive\n", False),
                                          (0, "deactivating\n", True), (1, "", None), (0, "", None)])
def test_unit_active_counts_cant_tell_as_running(monkeypatch, rc, out, alive):
    import subprocess
    from magictodo import runner
    monkeypatch.setattr(runner.subprocess, "run",
                        lambda *a, **k: subprocess.CompletedProcess(a[0], rc, out, "Failed to retrieve unit "
                                                                    "state: Transport endpoint is not connected"))
    assert runner.unit_active("todo-dispatch-run-x") is (True if alive is None else alive)
    assert runner.unit_state("todo-dispatch-run-x") == (out.strip() if alive is not None else None)


def test_unit_active_hung_systemctl_counts_as_running(monkeypatch):
    import subprocess
    from magictodo import runner

    def hang(*a, **k):
        raise subprocess.TimeoutExpired(a[0], 20)
    monkeypatch.setattr(runner.subprocess, "run", hang)
    assert runner.unit_active("todo-dispatch-run-x") is True


# --- an independent split's parts run side by side in an opted-in project (MTD-qvq3ds) --------------

def split_tasks(env, cwd, n=3):
    par = add(env.store, "Big job", assignee="claude", assignee_cwd=str(cwd) if cwd else None)
    with env.store.transaction("claude") as txn:
        kids = [ops.add(txn, f"Part {i}", parent=par["id"], assignee="claude")["id"] for i in range(1, n + 1)]
    return par["id"], kids


def cand_ids(env, intakes):
    return [t["id"] for t in dispatch.candidates(env.store.read(), {}, dt.date.today(), 3, intakes=intakes)]


@pytest.mark.parametrize("independent, parallel, together", [
    (True, True, True),      # independent, opted-in repo: the parts are candidates together
    (False, True, False),    # dependent: still in order
    (True, False, False),    # a repo without parallel runs: in order
    (True, None, False),     # no folder (scratch): in order
])
def test_split_parts_run_together_only_when_independent_in_an_opted_in_folder(shares, independent, parallel,
                                                                               together):
    repo = mkrepo(shares.tmp / "proj", parallel=bool(parallel)) if parallel is not None else None
    par, kids = split_tasks(shares, repo)
    intakes = {par: {"action": "split", "kind": "split", "independent": independent, "children": kids}}
    assert cand_ids(shares, intakes) == (kids if together else kids[:1])   # in run order; the parent waits
    why = dispatch.split_holds(shares.store.read(), intakes)
    assert why[par] == "After its 3 parts (3 left)"
    assert (kids[1] in why) is not together
    for k in kids:   # the parent runs last in both
        with shares.store.transaction("test") as txn:
            ops.complete(txn, k)
    assert cand_ids(shares, intakes) == [par]


def test_a_plan_is_never_parallel(shares):
    repo = mkrepo(shares.tmp / "proj")
    par, kids = split_tasks(shares, repo, n=2)
    intakes = {par: {"action": "plan", "kind": "plan", "independent": True, "children": kids}}
    assert cand_ids(shares, intakes) == kids[:1]


def test_independent_split_starts_parts_up_to_the_projects_cap_then_the_parent(shares, monkeypatch):
    """Through poll: the parts start side by side (the main copy, then a share) up to the repo's max
    (2), the third waits for room, and the parent runs after all of them."""
    repo = mkrepo(shares.tmp / "proj")
    par, kids = split_tasks(shares, repo)
    with dispatch.state_lock(shares.store) as box:
        box["state"].setdefault("intake", {})[par] = {"action": "split", "kind": "split", "independent": True,
                                                      "children": kids, "applied": True}
    dispatch.poll()
    rs = runs(shares)
    assert sorted(r["task"] for r in rs.values()) == sorted(kids[:2])
    assert sum(1 for r in rs.values() if r.get("share")) == 1
    why = dispatch.wait_reasons(shares.store)
    assert why[kids[2]] == "Project busy: 2 of 2 jobs running" and why[par] == "After its 3 parts (3 left)"
    text = dispatch.render_prompt(shares.store.read(), kids[1], repo, 1,
                                  intakes={par: {"kind": "split", "independent": True, "children": kids}})
    assert "Part 2 of 3" in text and "side by side" in text and "Earlier parts" not in text


# --- follow-through: an answered Ask Alex ticket adds a Claude task (MTD-zp8btv) -------------

@pytest.fixture
def followup(env):
    """A Pebble project life/area/alpha (in the index as a folder added by hand) and coordinator.ask
    answering queued follow-up answers (none once they run out); coord_followup on, backlog off.
    env.ask(title, answer) files an answered Ask Alex ticket through the fake pb."""
    from magictodo import pebble
    env.mp.setenv("MAGICTODO_CONFIG", str(env.tmp / "cfg"))
    alpha = Path(os.environ["MAGICTODO_LIFE"]) / "area/alpha"
    alpha.mkdir(parents=True)
    (env.tmp / "cfg").mkdir()
    (env.tmp / "cfg/pebble.json").write_text(json.dumps({"extra": [str(alpha)]}))
    answers, prompts = [], []

    def ask(prompt, **kw):
        if kw.get("kind") == "coord-intake":
            return {"text": '{"action": "run", "size": "normal", "reason": "test"}', "cost": 0}
        prompts.append({**kw, "prompt": prompt})
        a = answers.pop(0) if answers else {"action": "none", "reason": "nothing to do"}
        if isinstance(a, Exception):
            raise a
        return {"text": a if isinstance(a, str) else json.dumps(a), "cost": 0.002}
    env.mp.setattr(coordinator, "ask", ask)

    def file_ask(title="Ask Alex: tea or coffee?", answer="Coffee, and order beans."):
        tid = pebble.run_pb(alpha, "create", title, "--description", "Recommended default: tea.")["id"]
        pebble.run_pb(alpha, "update", tid, "--status", "blocked")
        if answer:
            pebble.run_pb(alpha, "comments", "add", tid, pebble.ANSWER_PREFIX + answer)
            pebble.run_pb(alpha, "update", tid, "--status", "open")
        return tid
    env.config = lambda **kw: (env.tmp / "dispatch.json").write_text(
        json.dumps({"coord_followup": True, "backlog": "off", **kw}))
    env.config()
    env.alpha, env.answers, env.prompts, env.file_ask = alpha, answers, prompts, file_ask
    env.fu = lambda: dispatch.followup_new(env.store, dispatch.config())
    return env


FOLLOW = {"action": "task", "title": "Order coffee beans", "notes": "Alex chose coffee (ticket {tid}); order beans.",
          "size": "trivial", "reason": "the answer unblocks the order"}


def followup_state(store):
    with dispatch.state_lock(store) as box:
        st = box["state"]
        box["state"] = None
    return st


def test_followup_answered_ticket_adds_one_claude_task_in_the_project(followup):
    tid = followup.file_ask()
    followup.answers.append({**FOLLOW, "notes": FOLLOW["notes"].format(tid=tid)})
    dispatch.poll()
    [kw] = followup.prompts
    assert kw["kind"] == "coord-followup" and kw["model"] == "haiku" and kw["cwd"] == str(followup.alpha)
    assert "Ask Alex: tea or coffee?" in kw["prompt"] and "Coffee, and order beans." in kw["prompt"]
    [t] = [t for t in followup.store.read().values() if t["title"] == "Order coffee beans"]
    assert t["assignee"] == "claude" and t["assignee_cwd"] == str(followup.alpha) and t["parent"] is None
    assert {"model:sonnet", "effort:low"} <= set(t["tags"])
    assert f"From Ask Alex ticket {tid} (answered " in t["notes"] and "Alex's answer: Coffee, and order beans." in t["notes"]
    st = followup_state(followup.store)
    rec = st["followups"][f"{followup.alpha}:{tid}"]
    assert rec["action"] == "task" and rec["task"] == t["id"] and rec["ticket"] == tid and rec["cost"] == 0.002
    assert st["intake"][t["id"]]["followup"] == f"{followup.alpha}:{tid}"   # pre-filled: not sized again
    assert any(k.startswith(t["id"] + "@") for k in followup.launched)       # and it ran
    # the Pebble ticket is untouched: still open with Alex's answer last
    from magictodo import pebble
    assert [a["id"] for a in pebble.answered(followup.alpha)] == [tid]
    dispatch.poll()
    assert len(followup.prompts) == 1
    assert sum(x["title"] == "Order coffee beans" for x in followup.store.read().values()) == 1


def test_followup_none_adds_nothing(followup):
    tid = followup.file_ask()
    followup.answers.append({"action": "none", "reason": "an open task covers it"})
    followup.fu()
    assert followup.store.read() == {}
    rec = followup_state(followup.store)["followups"][f"{followup.alpha}:{tid}"]
    assert rec["action"] == "none" and rec["reason"] == "an open task covers it"
    followup.fu()
    assert len(followup.prompts) == 1


@pytest.mark.parametrize("bad", [RuntimeError("claude timed out"), "no json here", '{"action": "task"}'])
def test_followup_failure_adds_nothing_records_the_error_and_is_not_retried(followup, bad):
    tid = followup.file_ask()
    followup.answers.append(bad)
    followup.fu()
    assert followup.store.read() == {}
    rec = followup_state(followup.store)["followups"][f"{followup.alpha}:{tid}"]
    assert rec["action"] == "error" and rec["error"] and "task" not in rec
    followup.fu()
    assert len(followup.prompts) == 1


@pytest.mark.parametrize("cfg", [{"coord_followup": False}, {"coord_followup": "off"}, {"coordinator": False}])
def test_followup_off_makes_no_call(followup, cfg):
    followup.file_ask()
    followup.config(**cfg)
    dispatch.poll()
    assert followup.prompts == [] and "followups" not in followup_state(followup.store)


def test_followup_at_most_three_calls_a_poll(followup):
    ids = [followup.file_ask(f"Ask Alex: question {i}?", f"answer {i}") for i in range(5)]
    followup.fu()
    assert len(followup.prompts) == 3
    followup.fu()
    assert len(followup.prompts) == 5
    followup.fu()
    assert len(followup.prompts) == 5
    assert set(followup_state(followup.store)["followups"]) == {f"{followup.alpha}:{i}" for i in ids}


def later(hours):
    return time_machine.travel(dt.datetime.now().astimezone() + dt.timedelta(hours=hours))


def test_followup_waits_for_the_backlog_then_acts(followup):
    followup.file_ask("Ask Alex: still waiting?", answer=None)
    followup.fu()
    assert followup.prompts == [] and not followup_state(followup.store).get("followups")
    tid = followup.file_ask()
    followup.config(backlog="on")     # alpha is active, so the backlog worker should start its answered asks
    followup.fu()
    assert followup.prompts == [] and not followup_state(followup.store).get("followups")   # its turn first
    # a ZZ test ask is not the backlog's (unless set on by hand), so it gets the call at once
    zz = followup.file_ask("ZZ test Ask Alex: which mug?", "the blue one")
    followup.answers.append({**FOLLOW, "title": "Use the blue mug", "notes": "x"})
    followup.fu()
    assert len(followup.prompts) == 1 and "Expected to be picked up" not in followup.prompts[0]["prompt"]
    [t] = followup.store.read().values()
    assert t["title"] == "ZZ test Use the blue mug"
    assert followup_state(followup.store)["followups"][f"{followup.alpha}:{zz}"]["task"] == t["id"]
    # still answered and not picked up after the grace: the follow-through acts, saying who should have
    with later(dispatch.FOLLOWUP_GRACE_H + 0.5):
        followup.fu()
    assert len(followup.prompts) == 2
    assert "the backlog worker should start it, but it has not" in followup.prompts[1]["prompt"]
    assert followup_state(followup.store)["followups"][f"{followup.alpha}:{tid}"]["action"] == "none"


def test_followup_waits_for_a_job_that_owns_the_answer(followup):
    from magictodo import jobs
    jobs.add(followup.store, "zz-alpha", cwd=str(followup.alpha), purpose="x", command="true")
    tid = followup.file_ask("ZZ test Ask Alex: which quote?", "the cheap one")
    followup.fu()
    assert followup.prompts == []
    with later(dispatch.FOLLOWUP_GRACE_H + 0.5):
        followup.fu()
    [kw] = followup.prompts
    assert "job zz-alpha should pick it up" in kw["prompt"]
    assert f"{followup.alpha}:{tid}" in followup_state(followup.store)["followups"]


def test_followup_old_answers_are_not_replayed(followup):
    tid = followup.file_ask()
    with later(24 * (dispatch.FOLLOWUP_MAX_DAYS + 1)):
        followup.fu()
    assert followup.prompts == []
    assert "over 7 days ago" in followup_state(followup.store)["followups"][f"{followup.alpha}:{tid}"]["skipped"]


def test_finishing_leaves_hidden_subtasks_open_and_says_what_it_ticked(env):
    """MTD-vql7id: a subtask hidden until later (a timer assigns it to Claude then) stays open when
    Claude finishes its parent, with the subtask above it; the plain open one is ticked; the result
    names both, after its first line."""
    par = add(env.store, "Book the doctor", assignee="claude")
    later = (dt.date.today() + dt.timedelta(days=2)).isoformat()
    with env.store.transaction("claude") as txn:   # Claude's own steps: not auto-assigned
        plain = ops.add(txn, "Look up doctors", parent=par["id"])
        group = ops.add(txn, "Monday", parent=par["id"])
        call = ops.add(txn, "Call UCSD", parent=group["id"])
        ops.edit(txn, call["id"], hide_until=later)
    dispatch.poll()
    tasks = env.store.read()
    assert tasks[par["id"]]["status"] == "done"
    assert tasks[plain["id"]]["status"] == "done"
    assert tasks[call["id"]]["status"] == "open" and tasks[group["id"]]["status"] == "open"
    res = tasks[par["id"]]["assignee_result"]
    assert res.startswith("Wrote the date into ok.txt")
    assert f"ticked with it: “Look up doctors” ({plain['id']})" in res
    assert "left open, still to come: " in res and f"({call['id']})" in res and f"({group['id']})" in res


def test_finishing_with_no_open_subtasks_adds_nothing(env):
    par = add(env.store, "Research X", assignee="claude")
    dispatch.poll()
    assert "Subtasks" not in env.store.read()[par["id"]]["assignee_result"]


# --- the read-only lane (readonly.py, docs/concurrency.md; todo mt9v) ----------------------------

@pytest.fixture
def lane(env):
    """env with the read-only lane on, launches held, and the judge answering from `lane.verdicts`
    (task title -> True/False; calls counted in `lane.judged`)."""
    env.mp.setitem(dispatch.DEFAULTS, "readonly_lane", "on")
    env.mp.setitem(dispatch.DEFAULTS, "readonly_sandbox", "off")   # the fake claude writes ok.txt into its cwd
    env.launch.hold = True
    env.verdicts, env.judged = {}, []

    def ask(prompt, **kw):
        if kw.get("kind") == "coord-readonly":
            title = next(line[7:] for line in prompt.splitlines() if line.startswith("Title: "))
            env.judged.append(title)
            v = env.verdicts.get(title, False)
            return {"text": json.dumps({"read_only": v, "reason": "only looks" if v else "edits code"}), "cost": 0}
        raise AssertionError(f"unexpected coordinator call {kw.get('kind')}")
    env.mp.setattr(coordinator, "ask", ask)
    env.folder = str(env.tmp / "proj")
    return env


def running(env, *tids):
    """unit_active: only the units of these tasks' runs are up."""
    units = {r["unit"] for r in runs(env).values() if r["task"] in tids}
    env.mp.setattr(dispatch, "unit_active", lambda unit=None: unit in units)


def test_readonly_task_runs_beside_the_folder_job(lane):
    one = add(lane.store, "Fix the parser", assignee="claude", assignee_cwd=lane.folder)
    dispatch.poll()
    running(lane, one["id"])
    two = add(lane.store, "What does the parser do?", assignee="claude", assignee_cwd=lane.folder, tags=["readonly"])
    dispatch.poll()
    assert lane.judged == []                                   # the tag decides: no call
    r = runs(lane)[f"{two['id']}@new"]
    assert r["status"] == "running" and r["readonly"] and r["ro_root"] == lane.folder
    assert r["cwd"] == lane.folder and r["readonly_why"] == "tagged readonly"
    assert Path(r["scratch"]).is_dir() and not r["scratch"].startswith(lane.folder + "/")
    lane.launch.hold = False
    dispatch.run(f"{two['id']}@new")                           # its own turn: deny rules and the lane's prompt
    args = (lane.tmp / "fake.args").read_text().split("\0")
    deny = json.loads(args[args.index("--settings") + 1])["permissions"]["deny"]
    assert f"Edit(/{lane.folder}/**)" in deny and "Bash(sl commit:*)" in deny and "Bash(git push:*)" in deny
    assert "Read-only run beside another job" in args[args.index("-p") + 1]
    assert runs(lane)[f"{two['id']}@new"]["status"] == "done"
    assert runs(lane)[f"{one['id']}@new"]["status"] == "running"   # the writer was never touched


needs_bwrap = pytest.mark.skipif(readonly.bwrap_works() is not None, reason="unprivileged bwrap does not work here")


@needs_bwrap
def test_readonly_run_cannot_write_its_folder(lane):
    """MTD-riuem8: with the sandbox on, the fake claude's plain open('ok.txt', 'w') in the folder fails."""
    lane.mp.setitem(dispatch.DEFAULTS, "readonly_sandbox", "on")
    Path(lane.folder).mkdir(parents=True, exist_ok=True)
    one = add(lane.store, "Fix the parser", assignee="claude", assignee_cwd=lane.folder)
    dispatch.poll()
    running(lane, one["id"])
    two = add(lane.store, "What does the parser do?", assignee="claude", assignee_cwd=lane.folder, tags=["readonly"])
    dispatch.poll()
    lane.launch.hold = False
    dispatch.run(f"{two['id']}@new")
    assert "--settings" in (lane.tmp / "fake.args").read_text().split("\0")   # claude did start, inside bwrap
    assert not (Path(lane.folder) / "ok.txt").exists()
    r = runs(lane)[f"{two['id']}@new"]
    assert r["status"] != "done" and "Read-only file system" in (r.get("error") or "")


def test_readonly_wrap_binds(tmp_path, monkeypatch):
    root = tmp_path / "proj"
    for d in (".sl", ".pebble", "sub/.pebble", "data", "other"):
        (root / d).mkdir(parents=True)
    monkeypatch.setenv("MAGICTODO_DATA", str(root / "data"))
    monkeypatch.setenv("MAGICTODO_STATE", str(tmp_path / "state"))   # outside the root: not bound
    got = readonly.writable(root, root / "sub", [root / "scratch-missing"])
    assert got == [root / ".sl", root / ".pebble", root / "data", root / "sub" / ".pebble"]
    monkeypatch.setattr(readonly, "bwrap_works", lambda: None)
    args, note = readonly.wrap(root, root / "sub")
    assert args[args.index("--ro-bind") + 1] == str(root) and args[-1] == "--" and note.startswith("sandboxed")
    assert ["--bind", str(root / ".sl"), str(root / ".sl")] == args[7:10]
    assert readonly.wrap("/", "/tmp") == ([], f"not sandboxed: / holds the home folder")
    monkeypatch.setattr(readonly, "bwrap_works", lambda: "bwrap is not installed")
    assert readonly.wrap(root, root) == ([], "not sandboxed: bwrap is not installed")
    r = {"readonly": True, "cwd": str(root), "ro_root": str(root)}
    assert "wrap" not in readonly.run_cfg(r, {"readonly_sandbox": "off"})
    assert readonly.run_cfg(r, {})["wrap"] == []   # on, but bwrap is missing: runs with the deny rules only
    assert runner.claude_cmd("hi", {"permission_mode": "default", "wrap": ["bw", "--"]}, None)[:3] == ["bw", "--", runner.claude_bin()]


def test_judge_decides_once_per_cycle(lane):
    lane.verdicts = {"Status of the parser tickets": True}
    one = add(lane.store, "Fix the parser", assignee="claude", assignee_cwd=lane.folder)
    dispatch.poll()
    running(lane, one["id"])
    q = add(lane.store, "Status of the parser tickets", assignee="claude", assignee_cwd=lane.folder)
    w = add(lane.store, "Rename the parser", assignee="claude", assignee_cwd=lane.folder)
    assert "checking whether it only reads" in dispatch.wait_reasons(lane.store)[q["id"]]
    dispatch.poll()
    assert sorted(lane.judged) == ["Rename the parser", "Status of the parser tickets"]
    assert runs(lane)[f"{q['id']}@new"]["readonly"]
    assert f"{w['id']}@new" not in runs(lane)                  # judged a writer: it waits
    assert dispatch.wait_reasons(lane.store)[w["id"]].startswith("Same folder as")
    dispatch.poll()
    assert len(lane.judged) == 2                               # verdicts are kept


def test_writes_tag_and_lane_off_never_judge(lane):
    one = add(lane.store, "Fix the parser", assignee="claude", assignee_cwd=lane.folder)
    dispatch.poll()
    running(lane, one["id"])
    add(lane.store, "Look at the parser", assignee="claude", assignee_cwd=lane.folder, tags=["writes"])
    dispatch.poll()
    lane.mp.setitem(dispatch.DEFAULTS, "readonly_lane", "off")
    add(lane.store, "Read the parser", assignee="claude", assignee_cwd=lane.folder, tags=["readonly"])
    dispatch.poll()
    assert lane.judged == [] and len(runs(lane)) == 1


def test_lane_cap_per_folder(lane):
    one = add(lane.store, "Fix the parser", assignee="claude", assignee_cwd=lane.folder)
    dispatch.poll()
    running(lane, one["id"])
    for n in ("A", "B", "C"):
        add(lane.store, f"Question {n}", assignee="claude", assignee_cwd=lane.folder, tags=["readonly"])
    dispatch.poll()
    ro = [r for r in runs(lane).values() if r.get("readonly")]
    assert len(ro) == 2                                         # readonly_per_folder; max_parallel 3 total


def test_needs_write_requeues_for_the_folder_and_resumes(lane):
    one = add(lane.store, "Fix the parser", assignee="claude", assignee_cwd=lane.folder)
    dispatch.poll()
    running(lane, one["id"])
    two = add(lane.store, "Why does the parser fail?", assignee="claude", assignee_cwd=lane.folder, tags=["readonly"])
    dispatch.poll()
    k2 = f"{two['id']}@new"
    lane.launch.hold = False
    lane.mp.setenv("FAKE_MODE", "needswrite")
    dispatch.run(k2)
    r = runs(lane)[k2]
    assert r["status"] == "interrupted" and r["write_needed"] and r["write_what"] == "fix line 3 of a.txt"
    t = lane.store.read()[two["id"]]
    assert t["assignee"] == "claude" and "needs-alex" not in t["tags"] and lane.notes == []
    lane.launch.hold = True
    dispatch.poll()                                             # the writer still holds the folder
    assert runs(lane)[k2]["status"] == "interrupted"
    assert dispatch.wait_reasons(lane.store)[two["id"]].startswith("Same folder as")
    lane.mp.setattr(dispatch, "unit_active", lambda unit=None: False)
    lane.mp.setattr(runner, "transcript_exists", lambda sid: True)
    lane.launch.hold = False
    lane.mp.setenv("FAKE_MODE", "done")
    dispatch.run(f"{one['id']}@new")                            # the writer finishes
    lane.launch.hold = True
    dispatch.poll()
    r = runs(lane)[k2]
    assert r["status"] == "running" and not r.get("readonly") and r["attempts"] == 1
    assert r["resumed_from"] == "s1" and r["after_readonly"] == "fix line 3 of a.txt"
    text = dispatch.Tasks().prepare(lane.store, r, dispatch.config())[0]
    assert "found it has to change files: fix line 3 of a.txt" in text


def test_needs_write_from_an_ordinary_run_is_a_hand_back(env):
    env.mp.setenv("FAKE_MODE", "needswrite")
    t = add(env.store, "Fix it", assignee="claude")
    dispatch.poll()
    assert runs(env)[f"{t['id']}@new"]["status"] == "handed_back"
    assert "needs-alex" in env.store.read()[t["id"]]["tags"]


def test_readonly_subtask_added_under_a_running_job_runs_now(lane):
    par = add(lane.store, "Build the importer", assignee="claude", assignee_cwd=lane.folder)
    dispatch.poll()
    running(lane, par["id"])
    lane.verdicts = {"How far is it?": True}
    with time_machine.travel(dt.datetime.now().astimezone() + dt.timedelta(seconds=2)):
        q = add(lane.store, "How far is it?", assignee="claude", parent=par["id"])
        w = add(lane.store, "Also add CSV", assignee="claude", parent=par["id"])
    assert "checking whether it only reads" in dispatch.wait_reasons(lane.store)[q["id"]]
    dispatch.poll()
    rq = runs(lane)[f"{q['id']}@new"]
    assert rq["readonly"] and rq["cwd"] == lane.folder
    assert f"{w['id']}@new" not in runs(lane)                  # a writer still waits for its parent
    assert dispatch.wait_reasons(lane.store)[w["id"]].startswith("After “Build the importer”")


def test_parse_needs_write():
    assert runner.parse_result("Found it\nSTATUS: needs-write fix a.txt") == (
        "needs-write", "Found it\n\nNeeds to write: fix a.txt")
    assert runner.parse_result("Found it\nSTATUS: needs write")[0] == "needs-write"


def test_readonly_settings_and_scratch(tmp_path):
    from magictodo import readonly
    s = readonly.settings(tmp_path)["permissions"]["deny"]
    assert f"Write(/{tmp_path}/**)" in s and "Bash(sl amend:*)" in s and "Bash(git status:*)" not in s
    assert readonly.scratch_dir(tmp_path / "work", "ab12", tmp_path / "proj") == tmp_path / "work" / "ab12"
    inside = readonly.scratch_dir(tmp_path / "work", "ab12", tmp_path)   # a task in a folder that holds work/
    assert not str(inside).startswith(str(tmp_path))
    assert readonly.parse('sure {"read_only": true, "reason": "x"}') == {"read_only": True, "reason": "x"}
