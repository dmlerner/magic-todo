"""todo-nl tests: the guard hook and handle(), with claude faked out (no quota spent).

The live tests (real claude -p, haiku) are in test_nl_live.py and only run with
MAGICTODO_LIVE_CLAUDE=1.
"""

import json
import shlex
import subprocess

import pytest

from magictodo import nl, nlguard
from magictodo.store import PROJECT_ROOT


@pytest.fixture(autouse=True)
def dirs(tmp_path, monkeypatch):
    monkeypatch.setenv("MAGICTODO_DATA", str(tmp_path / "data"))
    monkeypatch.setenv("MAGICTODO_STATE", str(tmp_path / "state"))
    monkeypatch.setenv("MAGICTODO_TODAY", "2026-11-09")
    return tmp_path


def bash(command):
    return {"tool_name": "Bash", "tool_input": {"command": command}}


# --- the guard ---------------------------------------------------------------

@pytest.mark.parametrize("command", [
    "touch /tmp/x",
    "echo hi",
    "todo list; touch /tmp/x",
    "todo list && touch /tmp/x",
    "todo list || touch /tmp/x",
    "todo list | sh",
    "todo list > /tmp/x",
    "todo list < /etc/passwd",
    "todo add \"x $(touch /tmp/x)\"",
    "todo add 'x `touch /tmp/x`'",
    "todo add x\ntouch /tmp/x",
    "todo add x \\; touch",
    "MAGICTODO_DATA=/tmp todo list",
    "/bin/sh -c 'todo list'",
    "env todo list",
    "todo list &",
    "(todo list)",
    "todo rm everything",
    "todo --source cli done x",
    "todo",
    "todo add 'unbalanced",
])
def test_guard_refuses(command):
    allowed, reason, rebuilt = nlguard.decide(bash(command), [], "/data")
    assert not allowed and rebuilt is None, reason


@pytest.mark.parametrize("tool", ["Read", "Write", "Edit", "WebFetch", "Task"])
def test_guard_refuses_other_tools(tool):
    allowed, _, _ = nlguard.decide({"tool_name": tool, "tool_input": {"file_path": "/etc/passwd"}}, [], "/d")
    assert not allowed


def test_guard_rebuilds_the_command():
    allowed, _, rebuilt = nlguard.decide(bash('todo add "Call mom (birthday)" --due tomorrow'), [], "/my data")
    assert allowed
    assert rebuilt == ("MAGICTODO_SOURCE=nl MAGICTODO_DATA='/my data' "
                       f"{shlex.quote(str(PROJECT_ROOT / 'bin/todo'))} add 'Call mom (birthday)' --due tomorrow")


def test_rebuilt_command_runs_from_a_path_with_spaces(tmp_path):
    data = tmp_path / "my data"
    _, _, rebuilt = nlguard.decide(bash('todo add "ZZ spaced"'), [], str(data))
    out = subprocess.run(["bash", "-c", rebuilt], capture_output=True, text=True)
    assert out.returncode == 0, out.stderr
    assert "ZZ spaced" in (data / "tasks.json").read_text()


@pytest.mark.parametrize("command", ["todo snooze abcd sat", "todo snooze abcd \"next week\"",
                                     "todo unsnooze abcd"])
def test_guard_allows_snooze(command):
    allowed, reason, rebuilt = nlguard.decide(bash(command), [], "/d")
    assert allowed and rebuilt.startswith("MAGICTODO_SOURCE=nl"), reason


def test_guard_caps_changes_per_phrase():
    trace = [{"allowed": True, "sub": "archive"}] * nlguard.MAX_ARCHIVES
    assert not nlguard.decide(bash("todo archive abcd"), trace, "/d")[0]
    assert nlguard.decide(bash("todo done abcd"), trace, "/d")[0]
    trace = [{"allowed": True, "sub": "done"}] * nlguard.MAX_WRITES
    assert not nlguard.decide(bash("todo add x"), trace, "/d")[0]
    assert nlguard.decide(bash("todo list"), trace, "/d")[0]  # reading is still fine
    # refused calls don't count
    trace = [{"allowed": False, "sub": None}] * 20
    assert nlguard.decide(bash("todo add x"), trace, "/d")[0]


def test_guard_hook_process(tmp_path):
    """The hook as Claude Code runs it: JSON in, decision out, trace appended, fails closed."""
    trace = tmp_path / "trace.jsonl"
    env = {"MAGICTODO_NL_TRACE": str(trace), "MAGICTODO_DATA": str(tmp_path / "d"), "PATH": "/usr/bin:/bin"}

    def run(stdin):
        return subprocess.run(nl.guard_command(), shell=True, input=stdin, capture_output=True,
                              text=True, env=env)

    p = run(json.dumps(bash("todo list; rm -rf ~")))
    assert json.loads(p.stdout)["hookSpecificOutput"]["permissionDecision"] == "deny"
    p = run(json.dumps(bash("todo done toilets")))
    out = json.loads(p.stdout)["hookSpecificOutput"]
    assert out["permissionDecision"] == "allow"
    # quoted only when the path needs it: the main copy is under "Google Drive", a parallel job's share is not
    assert out["updatedInput"]["command"].endswith(shlex.quote(str(PROJECT_ROOT / "bin" / "todo")) + " done toilets")
    assert [t["allowed"] for t in nl.read_jsonl(trace)] == [False, True]
    p = run("not json")
    assert p.returncode == 2  # blocks the call
    assert nl.guard_works()


def test_claude_is_launched_locked_down():
    cmd = nl.claude_command("hi", "haiku")
    assert cmd[cmd.index("--tools") + 1] == "Bash"
    assert cmd[cmd.index("--permission-mode") + 1] == "dontAsk"
    assert cmd[cmd.index("--setting-sources") + 1] == ""
    assert "--strict-mcp-config" in cmd and "--dangerously-skip-permissions" not in cmd
    hooks = json.loads(cmd[cmd.index("--settings") + 1])["hooks"]["PreToolUse"]
    assert hooks[0]["matcher"] == "*" and "magictodo.nlguard" in hooks[0]["hooks"][0]["command"]


def test_prompt_has_reference_tree_and_phrase(dirs):
    subprocess.run([str(nl.TODO), "add", "Things to polish"], check=True, capture_output=True)
    p = nl.build_prompt("add subtask x to things to polish", nl.task_tree(dirs / "data"))
    assert "Monday 2026-11-09" in p
    assert "todo add TITLE" in p and "Things to polish" in p
    assert p.rstrip().endswith('"add subtask x to things to polish"')
    assert "Google Keep" not in p
    k = nl.build_prompt("buy milk", [], source="keep")
    assert '"buy milk"' in k and "To-do checklist in Google Keep" in k and "due today" in k


def test_summary_line():
    assert nl.summary_line("I looked.\n\n**Added \"X\" due Fri**\n") == 'Added "X" due Fri'


# --- handle() and the inbox, with claude faked --------------------------------

def test_handle_logs_and_notifies(dirs, fake_claude):
    calls, sent = fake_claude
    rec = nl.handle("add Call the dentist", source="ha")
    assert rec["ok"] and rec["summary"] == 'Added "Call the dentist"'
    assert [e["op"] for e in rec["events"]] == ["add"]
    assert sent == ['Added "Call the dentist"']
    log = nl.read_jsonl(dirs / "state" / "nl.log")
    assert log[-1]["phrase"] == "add Call the dentist" and log[-1]["source"] == "ha"
    assert log[-1]["commands"][0]["command"] == 'todo add "Call the dentist"'


def test_summary_that_claims_a_change_that_did_not_happen(dirs, fake_claude):
    rec = nl.handle("whatever", send=False)
    assert rec["summary"] == "Nothing changed. Done the thing"


def test_dry_run_changes_nothing_real(dirs, fake_claude):
    _, sent = fake_claude
    rec = nl.handle("add Something", dry_run=True)
    assert rec["events"] and not sent
    assert not (dirs / "data" / "events.jsonl").exists()


def test_failure_is_reported(dirs, fake_claude):
    rec = nl.handle("fail")
    assert not rec["ok"] and rec["summary"] == 'Couldn\'t handle "fail": boom'


# --- notify(): the HA payload ----------------------------------------------------

def _capture_post(monkeypatch, tmp_path):
    seen = []
    tok = tmp_path / "tok"
    tok.write_text("t\n")
    monkeypatch.setattr(nl, "HA_TOKEN", tok)

    class Resp:
        def read(self):
            return b"[]"
    monkeypatch.setattr(nl.urllib.request, "urlopen", lambda req, timeout=0: seen.append(json.loads(req.data)) or Resp())
    return seen


def test_notify_plain_payload_has_no_data(monkeypatch, tmp_path):
    seen = _capture_post(monkeypatch, tmp_path)
    assert nl.notify("m", "T") is None
    assert seen == [{"title": "T", "message": "m"}]


def test_notify_passes_tag_click_action_and_buttons(monkeypatch, tmp_path):
    seen = _capture_post(monkeypatch, tmp_path)
    acts = [{"action": "MAGICTODO_REPLY_x", "title": "Reply", "behavior": "textInput"}]
    nl.notify("m", "T", tag="magictodo-job-x", url="https://u/#/claude/t/x", actions=acts)
    assert seen == [{"title": "T", "message": "m", "data": {
        "tag": "magictodo-job-x", "clickAction": "https://u/#/claude/t/x", "actions": acts}}]


# --- the app's words (UI 18) -------------------------------------------------

def test_prompt_verbs_come_from_the_app_table(dirs):
    table = nl.verbs_table()
    assert {v["id"] for v in table} >= {"done", "snooze", "claude", "seen", "reply"}
    snooze = next(v for v in table if v["id"] == "snooze")
    assert snooze["name"] == "Snooze…" and snooze["cli"] == "todo snooze" and "not today X" in snooze["said"]
    assert snooze["inverse"] == {"name": "Unsnooze", "cli": "todo unsnooze", "said": ["actually do X today", "unsnooze X"]}
    words = nl.verb_words()
    assert "- Snooze: `todo snooze`" in words and "- Unsnooze: `todo unsnooze`" in words
    assert "- Give to Claude: `todo edit --assign claude`" in words
    assert words in nl.build_prompt("snooze milk", [])
    # todo-nl may still only run what its guard allows: every command the section names is allowed
    for cmd in __import__("re").findall(r"`todo ([a-z]+)", words):
        assert cmd in nlguard.WRITE_COMMANDS, cmd
    assert "todo reply" not in words and "todo read" not in words
    assert "Not today" not in nl.SYSTEM
