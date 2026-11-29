"""The outcome contract of a job run (Jobs 2c, MTD-trn59c; magictodo/jobrun.py `contract`, runner.py):
the status-line resume, DUE: lines, the Ask Alex ticket a needs-alex run left out, tickets recorded
on the run, refusals and the trip, the usage limit. A fake claude (a script), no systemd, a fake pb."""

import datetime as dt
import json
import stat

import pytest

from magictodo import jobrun, jobs, outbox, pebble, runner
from magictodo.store import Store

FAKE = r"""#!/usr/bin/env python3
import json, os, sys, datetime
log = os.environ["FAKE_LOG"]
resume = "--resume" in sys.argv
open(log + (".args.status" if resume else ".args"), "w").write("\0".join(sys.argv[1:]))
mode = os.environ.get("FAKE_STATUS_MODE", "none") if resume else os.environ.get("FAKE_MODE", "done")
def out(ev):
    print(json.dumps({**ev, "session_id": "s1"}), flush=True)
def tool(i, cmd, result, err=False):
    out({"type": "assistant", "message": {"content": [{"type": "tool_use", "id": i, "name": "Bash", "input": {"command": cmd}}]}})
    out({"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": i, "content": result, "is_error": err}]}})
def finish(text, **kw):
    out({"type": "result", "subtype": "success", "is_error": False, "result": text, "total_cost_usd": 0.01, **kw})
out({"type": "system", "subtype": "init"})
if resume:
    finish({"none": "I looked at it.", "done": "DUE: 2026-12-01 check again\nSTATUS: done"}[mode]); sys.exit(0)
if mode == "files_ask":     # the session files its own Ask Alex ticket (pb writes the log)
    stamp = datetime.datetime.now(datetime.timezone.utc).isoformat().replace("+00:00", "Z")
    with open(os.path.join(os.getcwd(), ".pebble/issues.jsonl"), "a") as f:
        f.write(json.dumps({"type": "create", "issueId": "ZZ-own", "timestamp": stamp,
                            "data": {"title": "Ask Alex: take the quote?"}}) + "\n")
if mode == "refused3":
    for i in range(3):
        tool(f"r{i}", f"gmail send {i}", "REFUSED, NOT SENT: an SSN-shaped number is in the mail.", err=True)
if mode == "capped":      # one gmail loop-cap refusal (the guard's own trip cannot reach the registry in the sandbox)
    tool("c0", "gmail send x", "Exit code 3\nREFUSED, NOT SENT: loop cap: 3 mails per job per day reached. Job zz-test is now tripped (paused); stop.", err=True)
if mode == "sandboxed":   # phase 4: what the sandbox's refusals look like in the stream (2026-11-19)
    tool("s0", "echo x > /home/you/escape.txt", "Exit code 1\n(eval):1: read-only file system: /home/you/escape.txt", err=True)
    tool("s1", "curl http://192.168.1.40:8123/", "403\n<sandbox_violations>\ndeny network-outbound 192.168.1.40:8123 (host is on the deny list)\n</sandbox_violations>")
    tool("s2", "ls", "a.txt")
if mode == "quota":
    out({"type": "rate_limit_event", "rate_limit_info": {"status": "rejected", "resetsAt": 4102444800}})
    out({"type": "result", "subtype": "success", "is_error": True, "result": "Claude AI usage limit reached|4102444800"})
    sys.exit(1)
finish({"done": "Checked it\nDUE: 2026-11-20 call Bob\nDUE: 2026-11-25T09:30 recheck the portal\nSTATUS: done",
        "needs": "Need a decision on the $900 quote\nRecommended default: take it.\nSTATUS: needs-alex",
        "files_ask": "Filed a ticket about the quote\nSTATUS: needs-alex",
        "blocked": "Could not log in\nSTATUS: blocked the site wants a code",
        "blocked_due": "Could not log in\nDUE: 2026-11-21 try again\nSTATUS: blocked the site wants a code",
        "nostat": "Did a thing",
        "refused3": "Tried three times\nSTATUS: done",
        "capped": "The send was refused\nSTATUS: blocked loop cap",
        "sandboxed": "Some things were blocked\nSTATUS: done"}[mode])
"""


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("MAGICTODO_DISPATCH_CONFIG", str(tmp_path / "dispatch.json"))
    monkeypatch.setenv("MAGICTODO_DEPS", str(tmp_path / "deps.json"))
    monkeypatch.setenv("MAGICTODO_JOBS_PAUSED", str(tmp_path / "jobs.paused"))
    monkeypatch.setenv("CLAUDE_CODE_OAUTH_TOKEN", "test-token")
    fake = tmp_path / "claude"
    fake.write_text(FAKE)
    fake.chmod(fake.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setenv("MAGICTODO_CLAUDE", str(fake))
    monkeypatch.setenv("FAKE_LOG", str(tmp_path / "fake"))
    monkeypatch.setattr(jobrun, "launch", lambda key, job: jobrun.inner_run(key, Store()))
    monkeypatch.setattr(runner, "unit_active", lambda unit=None: False)
    monkeypatch.setattr(jobs, "busy", lambda store, name, **kw: [])
    notes = []
    monkeypatch.setattr(runner, "notify", lambda msg, title="", **kw: notes.append((title, msg)))
    folder = tmp_path / "proj"
    (folder / ".pebble").mkdir(parents=True)
    (folder / ".pebble/issues.jsonl").write_text("")
    prompt = tmp_path / "prompt.md"
    prompt.write_text("Check the thing.\n")
    filed = []

    def fake_pb(cwd, *args, **kw):   # pb create / update, writing the log as pb does
        filed.append(args)
        if args[0] == "create":
            stamp = dt.datetime.now(dt.timezone.utc).isoformat().replace("+00:00", "Z")
            with open(cwd / ".pebble/issues.jsonl", "a") as f:
                f.write(json.dumps({"type": "create", "issueId": "ZZ-filed", "timestamp": stamp,
                                    "data": {"title": args[1], "description": args[3]}}) + "\n")
            return {"id": "ZZ-filed", "success": True}
        return {"success": True}
    monkeypatch.setattr(pebble, "run_pb", fake_pb)

    class E:
        pass
    e = E()
    e.tmp, e.folder, e.prompt, e.mp, e.store, e.notes, e.filed = tmp_path, folder, prompt, monkeypatch, Store(), notes, filed
    jobs.add(e.store, "zz-test", cwd=str(folder), purpose="ZZ test job", prompt_file=str(prompt))
    return e


class W:
    def __init__(self):
        self.buf = []

    def write(self, s):
        self.buf.append(s)

    def flush(self):
        pass


def run(e, mode, status_mode="none"):
    e.mp.setenv("FAKE_MODE", mode)
    e.mp.setenv("FAKE_STATUS_MODE", status_mode)
    out, err = W(), W()
    rc = jobrun.run_job(e.store, "zz-test", "test", out=out, err=err)
    [r] = [r for r in e.store.runs().values() if r.get("job") == "zz-test"][-1:]
    return rc, r


def test_due_lines_replace_follow_ups(env):
    jobs.replace_due(env.store, "zz-test", [("2026-11-15", "old one")])
    rc, r = run(env, "done")
    assert rc == 0 and r["status"] == "done"
    assert jobs.pending_due(env.store, "zz-test") == [("2026-11-20", "call Bob"), ("2026-11-25T09:30", "recheck the portal")]
    assert any(s["summary"].startswith("Follow-ups: 2 stored") for s in env.store.steps(task="job:zz-test"))
    rc, r = run(env, "blocked")                       # blocked without DUE lines: follow-ups stand
    assert rc == 75 and r["status"] == "blocked" and r["blocked"] == "the site wants a code"
    assert len(jobs.pending_due(env.store, "zz-test")) == 2
    rc, r = run(env, "blocked_due")                   # blocked with some: they replace
    assert jobs.pending_due(env.store, "zz-test") == [("2026-11-21", "try again")]


def test_parse_due():
    due, bad = jobrun.parse_due("x\n- DUE: 2026-11-20 09:00 call\n**DUE: 2026-11-21T10:15 - b**\nDUE: soon do it\nDUE:2026-12-01")
    assert due == [("2026-11-20T09:00", "call"), ("2026-11-21T10:15", "b"), ("2026-12-01", "")]
    assert bad == ["DUE: soon do it"]


def test_no_status_line_resumes_once_then_fails_and_flags_failing(env):
    rc, r = run(env, "nostat", "none")
    assert rc == 75 and r["status"] == "failed" and r["no_status"]
    args = (env.tmp / "fake.args.status").read_text().split("\0")
    assert args[args.index("--resume") + 1] == "s1" and "DUE:" in args[1] and "STATUS: blocked" in args[1]
    assert jobs.get(env.store, "zz-test")["extra"]["failing"]["why"].startswith("the session ended without")
    from magictodo import jobhealth
    now = dt.datetime.now().astimezone()
    st = jobhealth.job_state(env.store, jobs.get(env.store, "zz-test"), now, units=set(), procs=[],
                             tickets={"asks": 0, "watches": 0})
    assert st["state"] == "failing"
    rc, r = run(env, "nostat", "done")                 # the resume gets the line: a good run clears it
    assert rc == 0 and r["status"] == "done" and r["result"].startswith("Did a thing")
    assert jobs.pending_due(env.store, "zz-test") == [("2026-12-01", "check again")]
    assert "failing" not in jobs.get(env.store, "zz-test")["extra"]


def test_needs_alex_without_a_ticket_files_one(env):
    rc, r = run(env, "needs")
    assert rc == 0 and r["status"] == "needs-alex" and r["ask_filed"] == "ZZ-filed"
    create, update = env.filed
    assert create[0] == "create" and create[1] == "ZZ test Ask Alex: Need a decision on the $900 quote"
    assert "Recommended default: take it." in create[3] and "zz-test" in create[3]
    assert update == ("update", "ZZ-filed", "--status", "blocked")
    assert r["tickets"] == [{"id": "ZZ-filed", "title": create[1], "by_runner": True}]
    assert env.notes == [("Claude job needs you: zz-test", "Need a decision on the $900 quote (ZZ-filed)")]
    assert pebble.recommended(create[3]) == "take it."   # the app offers it as the one-tap answer


def test_needs_alex_with_its_own_ticket_files_none(env):
    rc, r = run(env, "files_ask")
    assert rc == 0 and r["status"] == "needs-alex" and r["ask"] == "ZZ-own" and "ask_filed" not in r
    assert env.filed == [] and r["tickets"] == [{"id": "ZZ-own", "title": "Ask Alex: take the quote?"}]
    assert env.notes == [("Claude job needs you: zz-test", "Filed a ticket about the quote (ZZ-own)")]


def test_outbox_reads_the_tickets_recorded_on_the_run(env):
    run(env, "files_ask")
    since = dt.datetime.now().astimezone() - dt.timedelta(days=1)
    got = outbox.ticket_entries(env.store, outbox.run_windows(env.store), since)
    assert [(g["title"], g["detail"], g["job"]) for g in got] == [("Filed ZZ-own", "Ask Alex: take the quote?", "zz-test")]


def test_three_refusals_trip_the_job(env):
    rc, r = run(env, "refused3")
    assert rc == 0 and r["status"] == "done" and r["refusal_count"] == 3 and "refused" in r["warning"]
    j = jobs.get(env.store, "zz-test")
    assert jobs.state(j) == "tripped" and "3 refusals" in j["paused"]["reason"]
    assert "warning" in j["last_summary"]
    rc, _ = run(env, "done")
    assert rc == 75                                      # tripped: gated until Alex resumes it


def test_one_gmail_loop_cap_refusal_trips_the_job(env):
    """MTD-qzt8at: the runner trips on the guard's loop-cap line itself, since the guard's own
    `todo-job trip` cannot reach the registry from inside the sandbox."""
    rc, r = run(env, "capped")
    assert r["refusal_count"] == 1 and r["refusals"][0].get("trip")
    j = jobs.get(env.store, "zz-test")
    assert jobs.state(j) == "tripped" and "loop cap" in j["paused"]["reason"]


def test_usage_limit_blocks_and_holds_new_runs(env):
    rc, r = run(env, "quota")
    assert rc == 75 and r["status"] == "blocked" and r["quota_until"] == dt.datetime.fromtimestamp(4102444800).astimezone().isoformat(timespec="seconds")
    assert r["blocked"].startswith("quota")
    (env.tmp / "fake.args").unlink()
    rc, r2 = run(env, "done")                            # nothing starts before the reset (quota.gate)
    assert rc == 75 and r2["status"] == "skipped" and r2["skipped"].startswith("quota: plan usage limit")
    assert not (env.tmp / "fake.args").exists()          # no Claude started


def test_sandbox_refusals_show_on_the_run(env):
    """A shell write outside the folders and a network denial (a tool result that is not an
    error) both count; an ordinary result does not."""
    rc, r = run(env, "sandboxed")
    assert rc == 0 and r["refusal_count"] == 2
    assert "read-only file system" in r["refusals"][0]["detail"]
    assert "network-outbound" in r["refusals"][1]["detail"]
