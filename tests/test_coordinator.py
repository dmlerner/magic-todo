"""The coordinator's review (magictodo/coordinator.py): digest, answer parsing, fallbacks. No real
claude: coordinator.ask is replaced (conftest makes it raise). The review inside a run (send-back,
hand to Alex, shadow) is in tests/test_dispatch.py."""

import json
import os

import pytest

from magictodo import coordinator, metrics, route

REAL_ROUTE_ASK = route.ask   # taken at import, before conftest's stand-ins replace them per test
REAL_ASK = coordinator.ask


def task(**kw):
    return {"id": "ab12", "title": "Write the report", "parent": None, "tags": ["work"], "due": "2026-11-20",
            "repeat": None, "notes": "Two pages.", "status": "open", "archived": False, "created": "1",
            "completed": None, **kw}


def step(i, kind, summary, **data):
    return {"id": i, "kind": kind, "summary": summary, "turn": 0, "time": f"2026-11-14T10:{i:02d}:00", "data": data}


STEPS = [
    step(1, "start", "Started on sonnet", model="sonnet", attempt=1),
    step(2, "tool", "Write ~/x/report.md", tool="Write", file="/tmp/x/report.md", ok=True),
    step(3, "tool", "$ pandoc report.md -o report.pdf", tool="Bash", ok=False, output="pandoc: not found\nmore"),
    step(4, "tool", "$ ls", tool="Bash", ok=True),
    step(5, "text", "Done", text="Done"),
]


def tasks_with_subs():
    t = task()
    subs = {"s1": task(id="s1", title="Outline", parent="ab12", status="done", created="2"),
            "s2": task(id="s2", title="Charts", parent="ab12", created="3")}
    return t, {"ab12": t, **subs}


def test_digest_has_the_task_the_evidence_and_the_final_message():
    t, tasks = tasks_with_subs()
    run = {"attempts": 2, "refusal_count": 1, "refusals": [{"summary": "$ gmail send", "detail": "REFUSED"}]}
    d = coordinator.review_digest(t, tasks, run, STEPS, "Wrote report.md\nAll done.",
                                  artifacts=[{"kind": "file", "target": "/tmp/x/report.md"}])
    assert "Title: Write the report" in d and "Tags: work" in d and "Due: 2026-11-20" in d and "Two pages." in d
    assert "- [x] Outline" in d and "- [ ] Charts" in d
    assert "attempt 2, model sonnet, 4.0 minutes" in d
    assert "Bash 2" in d and "Write 1" in d
    assert "/tmp/x/report.md" in d and "$ pandoc report.md -o report.pdf: pandoc: not found" in d
    assert "Refused tool calls: 1" in d and "$ gmail send" in d
    assert "Deliverables it filed: file /tmp/x/report.md" in d
    assert "Subtasks left open: Charts" in d
    assert d.rstrip().endswith("All done.")
    assert "earlier review" not in d
    d2 = coordinator.review_digest(t, tasks, run, STEPS, "x", earlier="Make the PDF")
    assert "You sent the work back with: Make the PDF" in d2


def test_digest_respects_the_cap_and_keeps_title_and_final_head():
    t, tasks = tasks_with_subs()
    t["notes"] = "n" * 5000
    many = [step(1, "start", "Started")] + [
        step(i, "tool", f"$ cmd{i} " + "y" * 170, tool="Bash", ok=False, output="z" * 400) for i in range(2, 500)] + [
        step(i, "tool", f"Write /f{i}", tool="Write", file=f"/f{i}") for i in range(500, 600)]
    body = "FINALHEAD " + "w" * 9000
    d = coordinator.review_digest(t, tasks, {"attempts": 1}, many, body, earlier="e" * 2000)
    assert len(d) <= coordinator.DIGEST_MAX
    assert "Title: Write the report" in d
    assert body[:coordinator.FINAL_KEEP] in d
    assert "characters cut" in d


@pytest.mark.parametrize("text, verdict, message", [
    ('{"verdict": "accept", "reason": "looks done"}', "accept", ""),
    ('Sure. {"verdict": "send_back", "reason": "pdf missing", "message": "Make the PDF {now}"} trailing', "send_back",
     "Make the PDF {now}"),
    ('{"verdict": "alex", "reason": "needs his login"}', "alex", ""),
    ('{"verdict": "send-back", "reason": "r", "message": "m"}', "send_back", "m"),
    ('{"verdict": "follow up", "reason": "r", "title": "Add it", "message": "m"}', "follow_up", "m"),
])
def test_parse_review(text, verdict, message):
    got = coordinator.parse_review(text)
    assert got["verdict"] == verdict and got["message"] == message


def test_parse_review_follow_up_title():
    assert coordinator.parse_review('{"verdict": "follow_up", "reason": "r", "title": "Add  it", "message": "m"}')["title"] == "Add it"
    assert coordinator.parse_review('{"verdict": "follow_up", "reason": "r", "message": "Do the rest"}')["title"] == "Do the rest"


def test_parse_review_clips():
    got = coordinator.parse_review(json.dumps({"verdict": "send_back", "reason": "r" * 500, "message": "m" * 900}))
    assert len(got["reason"]) <= 200 and len(got["message"]) <= 600


@pytest.mark.parametrize("text", [
    "no json here",
    '{"verdict": "maybe", "reason": "?"}',
    '{"verdict": "send_back", "reason": "no message"}',
    '{"verdict": "follow_up", "reason": "no message"}',
    '["accept"]',
])
def test_parse_review_refuses_nonsense(text):
    with pytest.raises(ValueError):
        coordinator.parse_review(text)


def test_review_calls_ask_once_with_its_settings(monkeypatch):
    seen = []

    def ask(prompt, **kw):
        seen.append((prompt, kw))
        return {"text": '{"verdict": "accept", "reason": "fine"}', "cost": 0.003}
    monkeypatch.setattr(coordinator, "ask", ask)
    t, tasks = tasks_with_subs()
    rec = coordinator.review(t, tasks, {}, STEPS, "Done it", model="sonnet", effort="low", timeout=90,
                             key="ab12@new", cwd="/tmp/x")
    assert rec["verdict"] == "accept" and rec["reason"] == "fine" and rec["cost"] == 0.003 and rec["error"] is None
    assert rec["model"] == "sonnet" and rec["at"]
    [(prompt, kw)] = seen
    assert "Title: Write the report" in prompt and "Done it" in prompt and '"verdict"' in prompt
    assert kw == {"kind": "coord-review", "model": "sonnet", "effort": "low", "system": coordinator.REVIEW_SYSTEM,
                  "timeout": 90, "task": "ab12", "key": "ab12@new", "cwd": "/tmp/x"}


@pytest.mark.parametrize("fail", ["timeout", "bad json", "nonzero"])
def test_review_falls_back_to_accept(monkeypatch, fail):
    def ask(prompt, **kw):
        if fail == "bad json":
            return {"text": "I think it is fine", "cost": 0.001}
        raise RuntimeError("timed out after 90s" if fail == "timeout" else "exit 1")
    monkeypatch.setattr(coordinator, "ask", ask)
    t, tasks = tasks_with_subs()
    rec = coordinator.review(t, tasks, {}, STEPS, "x", model="sonnet", effort="low", timeout=90)
    assert rec["verdict"] == "accept" and rec["error"]


@pytest.mark.parametrize("status,ended", [("needs-alex", "ended with STATUS: needs-alex"),
                                           (None, "ended without a STATUS line, even when asked for one")])
def test_review_of_a_hand_back_uses_its_own_prompt(monkeypatch, status, ended):
    """MTD-eoblin: a needs-alex or no-status ending gets the hand-back prompt: alex, send_back (or
    follow_up on the last round) and accept."""
    seen = []

    def ask(prompt, **kw):
        seen.append((prompt, kw))
        return {"text": '{"verdict": "send_back", "reason": "a preference", "message": "Pick one"}', "cost": 0.001}
    monkeypatch.setattr(coordinator, "ask", ask)
    t, tasks = tasks_with_subs()
    rec = coordinator.review(t, tasks, {}, STEPS, "Which colour?", model="haiku", effort="low", timeout=90,
                             status=status)
    assert rec["verdict"] == "send_back" and rec["handback"] is True and rec["message"] == "Pick one"
    [(prompt, kw)] = seen
    assert kw["system"] == coordinator.HANDBACK_SYSTEM.format(ended=ended) and ended in kw["system"]
    assert "Which colour?" in prompt and '"verdict": "send_back"' in prompt and '"verdict": "follow_up"' not in prompt
    assert "Assistant" in prompt and "recommended" in prompt
    coordinator.review(t, tasks, {}, STEPS, "x", model="haiku", effort="low", timeout=90, status=status, final=True)
    assert '"verdict": "follow_up"' in seen[1][0] and '"verdict": "send_back"' not in seen[1][0]


def test_review_of_a_hand_back_falls_back_to_alex(monkeypatch):
    monkeypatch.setattr(coordinator, "ask", lambda prompt, **kw: {"text": "hmm", "cost": 0})
    t, tasks = tasks_with_subs()
    rec = coordinator.review(t, tasks, {}, STEPS, "x", model="haiku", effort="low", timeout=90, status="needs-alex")
    assert rec["verdict"] == "alex" and rec["error"]


def test_review_skips_the_call_while_the_usage_limit_holds(monkeypatch):
    monkeypatch.setattr(coordinator, "ask", lambda prompt, **kw: pytest.fail("called"))
    t, tasks = tasks_with_subs()
    rec = coordinator.review(t, tasks, {}, STEPS, "x", model="sonnet", effort="low", timeout=90,
                             runs={"k": {"quota_until": "2099-01-01T00:00:00+00:00"}})
    assert rec["verdict"] == "accept" and "usage limit" in rec["error"]


def test_ask_is_route_ask_with_effort(tmp_path, monkeypatch):
    """coordinator.ask goes through the real route.ask (one implementation) with --effort and its
    own system prompt; a fake claude prints its args."""
    fake = tmp_path / "claude"
    fake.write_text("#!/usr/bin/env python3\nimport json, os, sys\n"
                    "print(json.dumps({'result': json.dumps({'args': sys.argv[1:], 'cwd': os.getcwd()}),"
                    " 'total_cost_usd': 0.002}))\n")
    fake.chmod(0o755)
    monkeypatch.setenv("MAGICTODO_CLAUDE", str(fake))
    monkeypatch.setattr(route, "ask", REAL_ROUTE_ASK)
    monkeypatch.setattr(metrics, "used7d", lambda: None)
    rows = []
    monkeypatch.setattr(metrics, "record_call", lambda kind, usage, **kw: rows.append((kind, kw)))
    out = REAL_ASK("PROMPT", kind="coord-review", model="sonnet", system="SYS", effort="low", timeout=5,
                   task="ab12", key="ab12@new", cwd="/somewhere")
    args = json.loads(out["text"])["args"]
    assert args[args.index("--effort") + 1] == "low" and args[args.index("--system-prompt") + 1] == "SYS"
    assert args[args.index("--tools") + 1] == "" and args[args.index("--max-turns") + 1] == "1"
    assert not os.path.exists(json.loads(out["text"])["cwd"])
    [(kind, kw)] = rows
    assert kind == "coord-review" and kw["task"] == "ab12" and kw["key"] == "ab12@new" and kw["cwd"] == "/somewhere"


@pytest.mark.parametrize("stem, kind, attempt", [
    ("ab12_new-1-review1", "sendback", 1),
    ("ab12_new-reply2-review1", "sendback", None),
    ("ab12_new-1-status", "status", 1),
])
def test_parse_stem_sendback(stem, kind, attempt):
    got = metrics.parse_stem(stem)
    assert got["kind"] == kind and got["task"] == "ab12" and got["key"] == "ab12@new" and got["attempt"] == attempt


# --- replay (MTD-5b74n7) -----------------------------------------------------------------

def test_defaults_turn_the_review_on_with_haiku():
    """MTD-5b74n7 turned the review on and moved it to haiku (docs/orchestrator.md "Replay result").
    conftest switches it off for every test, so this reads the module's own values."""
    import importlib
    from magictodo import dispatch
    src = importlib.util.find_spec("magictodo.dispatch").origin
    text = open(src).read()
    assert '"coord_review": "on",' in text and '"coord_model": "haiku",' in text
    assert dispatch.review_mode({"coordinator": True}) == "on"
    assert dispatch.review_mode({"coord_review": "nonsense"}) == "shadow"


def test_rewind_undoes_later_changes_and_adds():
    tasks = {"a": task(id="a", status="done", completed="x"), "s": task(id="s", parent="a", status="done"),
             "n": task(id="n", parent="a")}
    events = [
        {"time": "2026-11-14T09:00:00-08:00", "op": "edit", "changes": {"a": {"title": ["Old", "Write the report"]}}},
        {"time": "2026-11-14T10:00:00-08:00", "op": "done",
         "changes": {"a": {"status": ["open", "done"], "completed": [None, "x"]}, "s": {"status": ["open", "done"]}}},
        {"time": "2026-11-14T10:01:00-08:00", "op": "add", "task": "n", "snapshot": {"id": "n"}, "changes": {}},
    ]
    then = coordinator.rewind(tasks, events, "2026-11-14T10:00:00-08:00")
    assert then["a"]["status"] == "open" and then["a"]["completed"] is None and then["s"]["status"] == "open"
    assert then["a"]["title"] == "Write the report" and "n" not in then
    assert tasks["a"]["status"] == "done" and "n" in tasks   # the input is not changed


def test_replay_reads_a_copy_and_prints_the_table(monkeypatch):
    import sqlite3
    from magictodo import ops
    from magictodo.store import Store
    store = Store()
    with store.transaction("test") as txn:
        a = ops.add(txn, "Write the report", assignee="claude")
        s = ops.add(txn, "Charts", parent=a["id"])
        b = ops.add(txn, "Fix the bug", assignee="claude")
        c = ops.add(txn, "Still running", assignee="claude")
    ka, kb, kc = (f"{x['id']}@new" for x in (a, b, c))
    with store.dispatch_state() as box:
        for k, t, status in ((ka, a, "done"), (kb, b, "done"), (kc, c, "running")):
            box["state"]["runs"][k] = {"task": t["id"], "title": t["title"], "status": status, "attempts": 1,
                                       "starts": ["2026-11-14T09:30:00"], "cwd": "/tmp/x", "model": "sonnet"}
    for k, t in ((ka, a), (kb, b), (kc, c)):
        store.add_step(t["id"], k, "start", "Started", {"attempt": 1, "model": "sonnet"})
        store.add_step(t["id"], k, "tool", "Write ~/x/report.md", {"tool": "Write", "file": "/tmp/x/report.md", "ok": True})
    store.add_step(a["id"], ka, "result", "Wrote it", {"status": "done", "text": "Wrote the report. STATUS-free body."})
    store.add_step(b["id"], kb, "result", "Fixed", {"status": "done", "text": "Fixed the bug."})
    with sqlite3.connect(store.db_path) as db:   # everything so far happened at 09:00 / 09:30
        db.execute("UPDATE events SET body = json_set(body, '$.time', '2026-11-14T09:00:00-08:00')")
        db.execute("UPDATE steps SET time = '2026-11-14T09:30:00-08:00'")
    with store.transaction("claude") as txn:
        ops.complete(txn, a["id"])               # the settles, later: ticks Charts too
        ops.complete(txn, b["id"])
    store.add_step(b["id"], kb, "message", "Also the other one", {"from": "alex", "text": "Also the other one"}, turn=1)
    before = (store.read(), store.runs(), store.steps(), store.events(), store.artifacts())

    calls = []

    def fake_ask(prompt, **kw):
        calls.append((prompt, kw))
        verdict = "alex" if "Fix the bug" in prompt else "accept"
        return {"text": json.dumps({"verdict": verdict, "reason": f"said {verdict}"}), "cost": 0.001}
    monkeypatch.setattr(coordinator, "ask", fake_ask)
    lines = []
    rows = coordinator.replay(20, model="haiku", effort="low", out=lines.append)

    assert (store.read(), store.runs(), store.steps(), store.events(), store.artifacts()) == before
    assert [r["task"] for r in rows] == [b["id"], a["id"]]        # newest first; the running one skipped
    assert [r["verdict"] for r in rows] == ["alex", "accept"]
    assert [r["followed_up"] for r in rows] == ["replied", ""]
    assert all(kw["kind"] == "coord-replay" and kw["model"] == "haiku" and kw["effort"] == "low" for _, kw in calls)
    pa = next(p for p, _ in calls if "Write the report" in p)
    assert "- [ ] Charts" in pa and "Subtasks left open: Charts" in pa   # as it was when the run ended
    assert "Wrote the report." in pa and "Write 1" in pa
    text = "\n".join(lines)
    assert "said alex" in text and "Fix the bug" in text
    assert "2 runs (haiku, effort low): accept 1, send_back 0, follow_up 0, alex 1; followed up 1; mean cost $0.0010" in text


# --- intake (MTD-oex446) ---------------------------------------------------------------------

def _t(**kw):
    base = {"id": "aaaa", "title": "Look up the date", "tags": [], "notes": "", "assignee": "claude", "status": "open",
            "archived": False, "parent": None, "assignee_cwd": None, "capture": None}
    return {**base, **kw}


def test_intake_digest_content_and_cap(tmp_path):
    life = tmp_path / "life"
    (life / "proj").mkdir(parents=True)
    (life / "proj/CLAUDE.md").write_text("# P\n\nThe project about widgets.\n")
    cwd = str(life / "proj")
    task = _t(assignee_cwd=cwd, tags=["x"], notes="n" * 5000)
    peer = _t(id="bbbb", title="Other job", assignee_cwd=cwd)
    runs = {f"r{i}": {"task": f"z{i}", "title": f"old {i}", "status": "done", "cwd": cwd, "model": "sonnet",
                      "starts": ["2026-11-14T09:00:00"], "finished": f"2026-11-14T09:0{i}:00", "api_equiv_usd": 0.5}
            for i in range(7)}
    import os
    os.environ["MAGICTODO_LIFE"] = str(life)
    d = coordinator.intake_digest(task, {"tasks": {"aaaa": task, "bbbb": peer}, "runs": runs,
                                         "route": {"reason": "widgets"}, "attachments": ["a.png"]})
    assert "Title: Look up the date" in d and "Tags: x" in d and "a.png" in d
    assert "Runs in life/proj: The project about widgets." in d and "Why there: widgets" in d
    assert "Other job (queued)" in d
    assert d.count("old ") == 5 and "model sonnet, 6.0 min, $0.50" in d
    assert len(d) < 3000   # notes cut to 2000
    scratch = coordinator.intake_digest(_t(), {"tasks": {}, "runs": {}})
    assert "scratch: a one-off" in scratch
    huge = coordinator.intake_digest(_t(title="t" * 30000), {"tasks": {}, "runs": {}})
    assert len(huge) <= coordinator.DIGEST_MAX


def test_parse_intake_shapes():
    p = coordinator.parse_intake
    assert p('{"action":"run","size":"trivial","reason":"a lookup."}') == {"action": "run", "size": "trivial", "reason": "a lookup"}
    assert p('sure {"action":"run","size":"big"}')["size"] == "hard"
    split = ('{"action":"split","reason":"r","independent":true,"subtasks":'
             '[{"title":"a","size":"trivial"},{"title":"b"}]}')
    assert p(split, ("run", "split"))["subtasks"][0]["size"] == "trivial"
    assert p('{"action":"plan","reason":"r"}', ("run", "plan"))["action"] == "plan"
    # disabled actions fall to run/normal
    assert p(split, ("run",)) == {"action": "run", "size": "hard", "reason": "r"}
    assert p('{"action":"plan","reason":"r"}')["action"] == "run"
    for bad in ("no json", '{"action":"dance"}', "[1]"):
        with pytest.raises(ValueError):
            p(bad)


def test_parse_intake_split():
    p = coordinator.parse_intake
    both = ("run", "split")

    def ans(parts, **kw):
        return json.dumps({"action": "split", "reason": "two things.", "independent": True, "subtasks": parts, **kw})
    two = [{"title": " a ", "notes": " n ", "size": "Trivial"}, {"title": "b", "size": "huge"}]
    got = p(ans(two), both)
    assert got == {"action": "split", "size": "hard", "reason": "two things", "independent": True,
                   "subtasks": [{"title": "a", "notes": "n", "size": "trivial"}, {"title": "b", "notes": "", "size": "hard"}]}
    assert p(ans(two, independent="yes"), both)["independent"] is False   # only a real true
    run = {"action": "run", "size": "hard", "reason": "two things"}
    for bad in ([{"title": "a"}],                                   # too few
                [{"title": str(i)} for i in range(7)],              # too many
                [{"title": "a"}, {"title": "  "}],                  # an empty title
                [{"title": "a"}, {"title": "x" * 201}],             # a title over 200
                [{"title": "a"}, "b"],                              # not an object
                "two parts"):
        assert p(ans(bad), both) == run
    assert p(ans([{"title": str(i)} for i in range(6)]), both)["action"] == "split"
    assert p(ans(two)) == run   # split not offered: run/normal


def test_intake_prompt_offers_split_only_when_allowed(tmp_path, monkeypatch):
    life = tmp_path / "life"
    proj = life / "proj"
    (proj / ".pebble").mkdir(parents=True)
    (proj / "CLAUDE.md").write_text("# P\n\nWidgets.\n")
    monkeypatch.setenv("MAGICTODO_LIFE", str(life))
    state = tmp_path / "state"
    state.mkdir()
    monkeypatch.setenv("MAGICTODO_STATE", str(state))
    from magictodo import pebble
    tickets = [{"id": "P-1", "title": "Ready one", "status": "open", "blocked_by": []},
               {"id": "P-2", "title": "Waits on P-1", "status": "open", "blocked_by": ["P-1"]},
               {"id": "P-3", "title": "Ask Alex: x", "status": "blocked", "blocked_by": []}]
    (state / "pebble-cache.json").write_text(json.dumps({"version": pebble.CACHE_VERSION, "root": str(life),
                                                         "projects": {str(proj): {"tickets": tickets}}}))
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    mem = coordinator.memory_file(str(proj))
    mem.parent.mkdir(parents=True)
    mem.write_text("- [Widgets](widgets.md) - how widgets work\n" + "m" * 3000)
    assert "-life-proj/memory/MEMORY.md" in str(mem)
    t = _t(assignee_cwd=str(proj))
    ctx = {"tasks": {}, "runs": {}}
    plain = coordinator.intake_prompt(t, ctx)
    assert '"action": "split"' not in plain and "Ready one" not in plain and "Widgets](" not in plain
    both = coordinator.intake_prompt(t, ctx, ("run", "split"))
    assert '"action": "split"' in both and "2 to 6 parts" in both
    pl = coordinator.intake_prompt(t, ctx, ("run", "plan"))
    assert '"action": "plan"' in pl and "When unsure" in pl and '"action": "split"' not in pl
    assert '"action": "plan"' not in plain and '"action": "plan"' not in both
    assert "- Ready one" in both and "Waits on P-1" not in both and "Ask Alex" not in both
    assert "how widgets work" in both and "m" * 1600 not in both
    # no Pebble project, no memory: nothing added
    other = tmp_path / "elsewhere"
    other.mkdir()
    assert "pb ready" not in coordinator.intake_prompt(_t(assignee_cwd=str(other)), ctx, ("run", "split"))


def test_intake_passes_the_offered_actions(monkeypatch):
    seen = []
    split = {"action": "split", "reason": "r", "subtasks": [{"title": "a"}, {"title": "b"}]}
    monkeypatch.setattr(coordinator, "ask", lambda p, **kw: seen.append(p) or {"text": json.dumps(split), "cost": 0})
    assert coordinator.intake(_t(), {"tasks": {}, "runs": {}}, {"coord_model": "haiku"})["action"] == "run"
    rec = coordinator.intake(_t(), {"tasks": {}, "runs": {}}, {"coord_model": "haiku"}, ("run", "split"))
    assert rec["action"] == "split" and [s["title"] for s in rec["subtasks"]] == ["a", "b"]
    assert '"action": "split"' not in seen[0] and '"action": "split"' in seen[1]


def test_intake_never_raises(monkeypatch):
    def boom(prompt, **kw):
        raise RuntimeError("down")
    monkeypatch.setattr(coordinator, "ask", boom)
    rec = coordinator.intake(_t(), {"tasks": {}, "runs": {}}, {"coord_model": "haiku"})
    assert rec["action"] == "run" and rec["size"] == "hard" and "down" in rec["error"]
    monkeypatch.setattr(coordinator, "ask", lambda p, **kw: {"text": "words", "cost": 0.1})
    rec = coordinator.intake(_t(), {"tasks": {}, "runs": {}}, {"coord_model": "haiku"})
    assert rec["size"] == "hard" and rec["error"] and rec["cost"] == 0.1


def test_replay_intake_is_read_only_and_prints_verdict_beside_the_run(monkeypatch):
    from magictodo import ops
    from magictodo.store import Store
    store = Store()
    with store.transaction("test") as txn:
        a = ops.add(txn, "Look something up", assignee="claude")
        b = ops.add(txn, "Chosen by Alex", assignee="claude", tags=["model:opus"])
    with store.dispatch_state() as box:
        for t, n in ((a, 3), (b, 1)):
            box["state"]["runs"][f"{t['id']}@new"] = {
                "task": t["id"], "title": t["title"], "status": "done", "starts": ["2026-11-14T09:00:00"],
                "finished": "2026-11-14T09:30:00", "cwd": "/tmp/x", "model": None, "api_equiv_usd": 2.0}
    for _ in range(3):
        store.add_step(a["id"], f"{a['id']}@new", "tool", "Agent x", {"tool": "Agent"})
    before = (store.read(), store.runs(), store.steps(), store.events())
    calls = []

    def fake_ask(prompt, **kw):
        calls.append(kw)
        return {"text": '{"action":"run","size":"trivial","reason":"lookup"}', "cost": 0.001}
    monkeypatch.setattr(coordinator, "ask", fake_ask)
    lines = []
    rows = coordinator.replay_intake(30, out=lines.append)
    assert (store.read(), store.runs(), store.steps(), store.events()) == before
    [r] = rows                                    # the Alex-chosen one is not sized
    assert r["size"] == "trivial" and r["minutes"] == 30 and r["subagents"] == 3 and r["real_cost"] == 2.0
    assert calls[0]["kind"] == "coord-replay"
    assert "trivial with a run over 20 min or subagents: 1" in "\n".join(lines)


# --- follow-through (MTD-zp8btv) --------------------------------------------------------------

def test_followup_digest_and_parse():
    import datetime as dt
    a = {"id": "A-1", "title": "Ask Alex: tea or coffee?", "description": "Recommended default: tea." + "x" * 5000,
         "answer": "coffee", "time": dt.datetime(2026, 11, 19, 9, 0, tzinfo=dt.timezone.utc), "project": "/p/alpha"}
    tasks = {"t1": {"id": "t1", "title": "Order beans", "assignee": "claude", "status": "open", "archived": False,
                    "tags": [], "assignee_cwd": "/p/alpha/sub"},
             "t2": {"id": "t2", "title": "Elsewhere", "assignee": "claude", "status": "open", "archived": False,
                    "tags": [], "assignee_cwd": "/p/beta"}}
    d = coordinator.followup_digest(a, {"tasks": tasks, "runs": {}, "blocks": ["A-2 Build the coffee corner"]})
    assert "Ticket A-1: Ask Alex: tea or coffee?" in d and "coffee" in d and "A-2 Build the coffee corner" in d
    assert "- Order beans (queued)" in d and "Elsewhere" not in d and len(d) < 6000
    assert coordinator.parse_followup('ok {"action": "none", "reason": "covered."}') == {"action": "none", "reason": "covered"}
    got = coordinator.parse_followup(json.dumps({"action": "task", "title": " Order   beans ", "notes": "n",
                                                 "size": "huge", "reason": "r"}))
    assert got == {"action": "task", "title": "Order beans", "notes": "n", "size": "normal", "reason": "r"}
    for bad in ("nothing", '{"action": "ask"}', '{"action": "task", "title": ""}', "[1]"):
        with pytest.raises(ValueError):
            coordinator.parse_followup(bad)
