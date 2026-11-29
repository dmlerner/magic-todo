"""How long tasks take (docs/timing.md): samples rebuilt from history, the timer and `took`, estimates,
predictions and the routes."""

import datetime as dt

import pytest
from fastapi import FastAPI
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient

from magictodo import ops, timing, timing_api
from magictodo.model import TodoError, normalise
from magictodo.store import Store

TZ = dt.timezone(dt.timedelta(hours=-8))
T0 = dt.datetime(2026, 11, 15, 10, 0, tzinfo=TZ)


def at(minutes: float) -> str:
    return (T0 + dt.timedelta(minutes=minutes)).isoformat(timespec="seconds")


def task(tid, title, **kw):
    return normalise({"id": tid, "title": title, "created": at(0), **kw})


def done(eid, tid, minute, source="claude", **kw):
    return {"id": eid, "time": at(minute), "source": source, "op": "done", "task": tid, "changes": {}, **kw}


def call(tid, start, end, kind="run"):
    return {"kind": kind, "task": tid, "key": f"{tid}@new", "started": at(start), "ended": at(end),
            "duration_ms": (end - start) * 60000, "cost_usd": 0.5, "project": "personal/magic-todo"}


@pytest.fixture
def store(tmp_path):
    return Store(tmp_path / "data")


# --- samples from history -------------------------------------------------------------------

def test_claude_job_and_its_steps():
    """A job's active time is its sessions; each step gets the session time since the previous tick,
    not the idle gap while Alex was away; steps ticked together share; a parent's sweep is no tick."""
    tasks = {t["id"]: t for t in [
        task("jjjj", "Fix the widget", assignee="claude"),
        task("s001", "Read the code", parent="jjjj"),
        task("s002", "Write the fix", parent="jjjj"),
        task("s003", "Test it", parent="jjjj"),
        task("s004", "Commit", parent="jjjj"),
        task("s005", "Left open, swept by the parent", parent="jjjj"),
    ]}
    calls = [call("jjjj", 1, 11), call("jjjj", 60, 70, kind="reply"), call("jjjj", 0, 1, kind="route")]
    events = [
        done("e1", "s001", 4),
        done("e2", "s002", 10),
        # Alex answers an hour later; the reply session ticks two steps at once
        done("e3", "s003", 69.9), done("e4", "s004", 70),
        {**done("e5", "jjjj", 71), "changes": {"jjjj": {}, "s005": {"status": ["open", "done"]}}},
    ]
    d = timing.Data(tasks, events, calls)
    by = {s["task"]: s for s in d.samples()}
    job = by["jjjj"]
    assert job["kind"] == "claude" and job["how"] == "calls"
    assert job["active_s"] == 20 * 60                       # run + reply; routing is overhead
    assert job["wall_s"] == 71 * 60 and job["wait_s"] == 60
    assert by["s001"]["active_s"] == 3 * 60                 # from the session's start, not the task's creation
    assert by["s002"]["active_s"] == 6 * 60
    # minute 10 -> 70: only session time counts (10 -> 11 of the run, 60 -> 70 of the reply), split
    # between the two steps ticked together
    assert by["s003"]["active_s"] == by["s004"]["active_s"] == 5.5 * 60
    assert "s005" not in by


def test_undone_completion_is_not_a_sample():
    tasks = {"aaaa": task("aaaa", "Water plants", repeat={"every": "1w", "from": "completion"})}
    events = [done("e1", "aaaa", 30, source="web", took_s=300),
              {"id": "e2", "time": at(31), "source": "web", "op": "undo", "task": "aaaa", "undoes": "e1", "changes": {}}]
    assert timing.Data(tasks, events).samples() == []


def test_test_tasks_are_left_out():
    tasks = {"aaaa": task("aaaa", "ZZ test water plants")}
    assert timing.Data(tasks, [done("e1", "aaaa", 5, source="web", took_s=60)]).samples() == []


def test_alex_repeating_chore_wall_from_due():
    tasks = {"aaaa": task("aaaa", "Clean toilets", repeat={"every": "3w", "from": "completion"})}
    ev = done("e1", "aaaa", 60 * 24 * 2, source="web", took_s=1200, timer=True)
    ev["changes"] = {"aaaa": {"due": ["2026-11-15", "2026-12-08"]}}
    s, = timing.Data(tasks, [ev]).samples()
    assert s["kind"] == "alex" and s["how"] == "timer" and s["active_s"] == 1200
    assert s["wall_s"] == pytest.approx((T0 - T0.replace(hour=0)).total_seconds() + 2 * 86400)


# --- the timer, took, estimates -----------------------------------------------------------------

def test_timer_records_took_on_done(store):
    with store.transaction("test") as txn:
        t = ops.add(txn, "Clean toilets", repeat={"every": "3w", "from": "completion"})
    timing.timer(store, "web", t["id"], True)
    tasks = store.read()
    assert tasks[t["id"]]["started"]
    # pretend it was started 20 minutes ago
    with store.transaction("test") as txn:
        began = (dt.datetime.now().astimezone() - dt.timedelta(minutes=20)).isoformat(timespec="seconds")
        txn.set(t["id"], started=began)
        txn.emit("edit", t["id"])
    with store.transaction("web") as txn:
        ops.complete(txn, t["id"])
    ev = [e for e in store.events() if e["op"] == "done"][-1]
    assert ev["timer"] is True and abs(ev["took_s"] - 1200) < 5
    assert store.read()[t["id"]]["started"] is None
    s, = timing.Data.load(store).samples()
    assert s["how"] == "timer" and abs(s["active_s"] - 1200) < 5


def test_timer_left_overnight_measures_nothing(store):
    with store.transaction("test") as txn:
        t = ops.add(txn, "Laundry")
        txn.set(t["id"], started=(dt.datetime.now().astimezone() - dt.timedelta(hours=20)).isoformat())
        txn.emit("edit", t["id"])
    with store.transaction("web") as txn:
        ops.complete(txn, t["id"])
    ev = [e for e in store.events() if e["op"] == "done"][-1]
    assert "took_s" not in ev
    assert store.read()[t["id"]]["started"] is None


def test_stop_without_timer_is_an_error(store):
    with store.transaction("test") as txn:
        t = ops.add(txn, "Laundry")
    with pytest.raises(TodoError):
        timing.timer(store, "web", t["id"], False)


def test_took_after_the_fact_replaces(store):
    with store.transaction("test") as txn:
        t = ops.add(txn, "Laundry")
    with pytest.raises(TodoError):
        timing.report_took(store, "web", t["id"], "20m")    # not done yet
    with store.transaction("web") as txn:
        ops.complete(txn, t["id"], took_s=600)
    timing.report_took(store, "web", t["id"], "25m")
    s, = timing.Data.load(store).samples()
    assert s["how"] == "reported" and s["active_s"] == 1500


def test_estimate_on_add_and_edit(store):
    with store.transaction("claude") as txn:
        t = ops.add(txn, "Write the parser", estimate=15)
    with store.transaction("web") as txn:
        ops.edit(txn, t["id"], estimate=20.25)
    assert store.read()[t["id"]]["estimate"] == 20.2
    d = timing.Data.load(store)
    assert d.estimates()[t["id"]] == (20.2, "web")
    with pytest.raises(TodoError):
        with store.transaction("web") as txn:
            ops.edit(txn, t["id"], estimate=-3)
    with store.transaction("web") as txn:
        ops.edit(txn, t["id"], estimate=None)
    assert timing.Data.load(store).estimates() == {}


@pytest.mark.parametrize("text,mins", [("20m", 20), ("1h30m", 90), ("1.5h", 90), ("90", 90), ("45s", 0.75),
                                       (12, 12), ("none", None), ("", None)])
def test_parse_minutes(text, mins):
    assert timing.parse_minutes(text) == mins


def test_parse_minutes_rejects():
    with pytest.raises(ValueError):
        timing.parse_minutes("soon")


# --- predictions ----------------------------------------------------------------------------------

def sample(tid, title, secs, kind="step", project="p", est=None, by=None, parent=None):
    return {"task": tid, "title": title, "parent_title": parent, "kind": kind, "how": "steps", "active_s": secs,
            "wall_s": secs, "wait_s": None, "done": at(0), "project": project, "estimate_min": est,
            "estimate_by": by, "cost_usd": None, "repeat": False}


def test_predict_own_history_first():
    pool = [sample("aaaa", "Clean toilets", s, kind="alex") for s in (900, 1200, 1500)]
    p = timing.Predictor(pool).predict(task("aaaa", "Clean toilets"), "alex", None, None)
    assert p["how"] == "history" and p["active_s"] == pytest.approx(1200, rel=0.01)


def test_predict_similar_titles():
    pool = [sample("a1", "Build the android app", 600), sample("a2", "Build android release", 700),
            sample("a3", "Commit and close ticket", 20), sample("a4", "Commit the change", 30)]
    pr = timing.Predictor(pool)
    p = pr.predict(task("x", "Build the android bundle"), "step", "p", None)
    assert p["how"] == "similar" and 500 < p["active_s"] < 800
    q = pr.predict(task("y", "Commit and close"), "step", "p", None)
    assert q["active_s"] < 60


def test_predict_from_estimate_uses_the_estimators_usual_miss():
    # Claude's estimates have run at twice the time
    pool = [sample(f"t{i}", f"thing {i}", 600, est=5, by="claude") for i in range(6)]
    pr = timing.Predictor(pool)
    p = pr.predict(task("x", "unrelated words"), "claude", None, None, estimate=(10, "claude"))
    assert p["how"] == "estimate" and p["active_s"] == pytest.approx(1200, rel=0.05)   # a job, no job data: step calibration × 2
    # with similar finished work (10m each): the corrected estimate (20m) and the data, blended
    q = pr.predict(task("y", "new thing"), "step", "p", None, estimate=(10, "claude"))
    assert q["how"] == "estimate" and q["active_s"] == pytest.approx(1200 ** 0.8 * 600 ** 0.2, rel=0.05)


def test_backtest_and_stats_run(store):
    tasks = {f"s{i:03d}": task(f"s{i:03d}", f"Step number {i % 3}", parent="jjjj") for i in range(12)}
    tasks["jjjj"] = task("jjjj", "A job", assignee="claude")
    events = [done(f"e{i}", f"s{i:03d}", i * 5 + 4) for i in range(12)] + [done("ej", "jjjj", 70)]
    d = timing.Data(tasks, events, [call("jjjj", 0, 70)])
    bt = timing.backtest(d)
    assert bt["kind"]["step"]["n"] > 0
    st = timing.stats(d)
    assert st["kinds"]["step"]["measured"] == 12


# --- routes ---------------------------------------------------------------------------------------

def test_routes(store, tmp_path, monkeypatch):
    monkeypatch.setenv("MAGICTODO_METRICS", str(tmp_path / "none.db"))
    app = FastAPI()

    @app.exception_handler(TodoError)
    def err(request, e):
        return JSONResponse({"error": str(e)}, status_code=400)

    timing_api.register(app, store, lambda r: "web", lambda data, event=None: JSONResponse(data))
    api = TestClient(app)
    with store.transaction("test") as txn:
        t = ops.add(txn, "Laundry")
    assert api.post(f"/api/tasks/{t['id']}/timer", json={"on": True}).json()["started"]
    assert api.post(f"/api/tasks/{t['id']}/timer", json={}).status_code == 400
    assert api.post(f"/api/tasks/{t['id']}/timer", json={"on": False}).json()["started"] is None
    with store.transaction("web") as txn:
        ops.complete(txn, t["id"])
    assert api.post(f"/api/tasks/{t['id']}/took", json={"took": "15m"}).json()["took_s"] == 900
    r = api.get(f"/api/tasks/{t['id']}/timing").json()
    assert r["history"][0]["active_s"] == 900
    assert r["prediction"] is None and r["progress"] is None   # done: its history says it all
    assert api.get("/api/timing").json() == {"estimates": {}}
    assert "kinds" in api.get("/api/timing/stats").json()


# --- wired through actions: the CLI and the real server -----------------------------------------

def test_cli_estimate_took_timer(tmp_path, capsys):
    from magictodo import cli
    import json
    assert cli.main(["--json", "add", "Mop the floor", "--estimate", "25m"]) == 0
    t = json.loads(capsys.readouterr().out)
    assert t["estimate"] == 25
    assert cli.main(["edit", t["id"], "--estimate", "1h30m"]) == 0
    capsys.readouterr()
    assert cli.main(["--json", "show", t["id"]]) == 0
    assert json.loads(capsys.readouterr().out)["estimate"] == 90
    assert cli.main(["edit", t["id"], "--estimate", "soon"]) == 1          # not a duration
    assert cli.main(["timer", "start", t["id"]]) == 0
    assert cli.main(["done", t["id"], "--took", "20m"]) == 0               # said wins over the timer
    assert cli.main(["took", t["id"], "22m"]) == 0
    capsys.readouterr()
    assert cli.main(["--json", "timing", t["id"]]) == 0
    tt = json.loads(capsys.readouterr().out)
    assert tt["history"][-1]["active_s"] == 22 * 60 and tt["started"] is None
    assert cli.main(["timing"]) == 0 and cli.main(["timing", "--backtest"]) == 0


def test_server_routes_and_fields(tmp_path, monkeypatch):
    from magictodo.server import create_app
    monkeypatch.setenv("MAGICTODO_METRICS", str(tmp_path / "none.db"))
    app = create_app(tmp_path / "data", cfg=tmp_path / "cfg", state=tmp_path / "state", web=tmp_path)
    token = (tmp_path / "cfg" / "token").read_text().strip()
    api = TestClient(app, headers={"Authorization": f"Bearer {token}"})
    t = api.post("/api/tasks", json={"title": "Mop", "estimate": "15m"}).json()
    assert t["estimate"] == 15
    assert api.patch(f"/api/tasks/{t['id']}", json={"estimate": 30}).json()["estimate"] == 30
    assert api.patch(f"/api/tasks/{t['id']}", json={"estimate": "x"}).status_code == 400
    assert api.post(f"/api/tasks/{t['id']}/timer", json={"on": True}).json()["started"]
    r = api.post(f"/api/tasks/{t['id']}/done", json={"took": 12})
    assert r.status_code == 200 and r.headers.get("X-Todo-Event")
    tt = api.get(f"/api/tasks/{t['id']}/timing").json()
    assert tt["history"][-1]["active_s"] == 720 and tt["history"][-1]["how"] == "reported"
    assert api.get("/api/tasks/zzzz/timing").status_code == 404
    assert api.get("/api/timing").status_code == 200


def test_running_job_with_steps_is_predicted_from_them():
    """An open job with 2+ steps, some open: time so far + its open steps (audit 2026-11-16), not its title."""
    tasks = {t["id"]: t for t in [
        task("jjjj", "Fix the widget", assignee="claude"),
        task("s001", "Read the code", parent="jjjj", status="done"),
        task("s002", "Write the fix", parent="jjjj", estimate=4),
        task("s003", "Commit", parent="jjjj", estimate=1),
    ]}
    events = [done("e1", "s001", 3)]
    d = timing.Data(tasks, events, [], live={"jjjj": at(1)}, now=T0 + dt.timedelta(minutes=6))
    p = timing.predict_task(d, "jjjj")
    assert p["how"] == "steps" and p["kind"] == "claude"
    assert p["active_s"] == pytest.approx(5 * 60 + 5 * 60, rel=0.01)   # 5m so far + 4m + 1m (no calibration yet)
    assert "2 open of 3 steps" in p["basis"]
    # one step only: back to the title-based prediction (none here, with no history)
    solo = {k: v for k, v in tasks.items() if k in ("jjjj", "s002")}
    assert timing.predict_task(timing.Data(solo, [], [], live={"jjjj": at(1)}, now=T0 + dt.timedelta(minutes=6)), "jjjj") is None


def test_calibration_is_per_kind_of_work():
    # Claude's step estimates run at a fifth, its job estimates at twice
    pool = ([sample(f"s{i}", f"step {i}", 60, est=5, by="claude") for i in range(6)]
            + [sample(f"j{i}", f"job {i}", 1200, est=10, by="claude", kind="claude") for i in range(6)])
    pr = timing.Predictor(pool)
    assert pr.calibrate(10, "claude", "step")[0] == pytest.approx(2)
    assert pr.calibrate(10, "claude", "claude")[0] == pytest.approx(20)
    # Alex's tasks: Claude's guesses of its own work never calibrate them (todo sc0k)
    assert pr.calibrate(10, "claude", "alex") == (10, 0)


def test_claude_estimate_of_a_chore_is_used_as_given():
    # Claude estimated its own steps at 10m and they took 2m; its 1h guess for a chore stays 1h
    pool = [sample(f"s{i}", f"step {i}", 120, est=10, by="claude") for i in range(8)]
    pr = timing.Predictor(pool)
    p = pr.predict({"id": "vent", "title": "Clean dryer vent duct"}, "alex", None, None, (60, "claude"))
    assert p["active_s"] == pytest.approx(3600) and p["basis"] == "estimate 1h (claude)"
    # a step of Claude's still gets the correction
    assert pr.predict({"id": "x", "title": "zz"}, "step", None, None, (10, "claude"))["active_s"] == pytest.approx(120, rel=0.3)


def test_cache_ignores_metrics_db_writes(store, tmp_path):
    m = tmp_path / "metrics.db"
    m.write_bytes(b"")
    a = timing.cached(store, m)
    m.write_bytes(b"x")   # metrics.db is written all the time: not a reason to rebuild
    assert timing.cached(store, m) is a


def test_settings_event_on_stream(store, tmp_path, monkeypatch):
    import asyncio
    from magictodo import runs_api
    cfg = tmp_path / "dispatch.json"
    monkeypatch.setenv("MAGICTODO_DISPATCH_CONFIG", str(cfg))

    async def go():
        async def gone():
            return False
        got = []
        async for chunk in runs_api.sse_stream(store, None, None, gone, max_seconds=3):
            got.append(chunk)
            if len(got) == 1:
                cfg.write_text("{}")
            if "event: settings" in chunk:
                return True
        return False
    assert asyncio.run(go())


def test_open_estimates_computed_once_per_data(store, monkeypatch):
    d = timing.cached(store)
    n = []
    real = timing._open_estimates
    monkeypatch.setattr(timing, "_open_estimates", lambda x: (n.append(1), real(x))[1])
    assert timing.open_estimates(d) is timing.open_estimates(d)
    assert len(n) == 1


def test_a_parallel_jobs_share_counts_as_its_main_project(tmp_path, monkeypatch):
    """MTD-oz7i9f: a share cwd (<state>/shares/<key>/<tid>) is filed under the main copy's folder."""
    from magictodo import share
    life, state = tmp_path / "life", tmp_path / "state"
    monkeypatch.setattr(share, "LIFE", life)
    monkeypatch.setenv("MAGICTODO_STATE", str(state))
    share._rel_of_key.cache_clear()
    (life / "a/b-c").mkdir(parents=True)
    (life / "a/b-c" / share.CONFIG).write_text("{}")
    (life / "a-b-c").mkdir()                       # same key, not parallel-enabled: loses
    (life / "x/y/.sl").mkdir(parents=True)
    live = state / "shares/x-y/k2"                 # a live share names its main copy
    (live / ".sl").mkdir(parents=True)
    (live / ".sl/sharedpath").write_text(str(life / "x/y/.sl"))
    gone = str(state / "shares/a-b-c/k1")          # already removed: matched by key
    assert timing.norm_project(gone) == "a/b-c"
    assert timing.norm_project(gone + "/sub") == "a/b-c/sub"
    assert timing.norm_project(str(live)) == "x/y"
    for other in (str(state / "shares/a-b-c/_bin"), str(state / "shares/nothing-here/k3"), "/tmp"):
        assert timing.norm_project(other) == other
    assert timing.norm_project("scratch/ab12") == "scratch"
    tasks = {"t": task("t", "job")}
    assert timing.project_of(tasks, "t", {"t": gone}) == "a/b-c"
    share._rel_of_key.cache_clear()


# --- the server's rebuilds reuse what did not change (MTD-7r1zgu) ------------------------------

def test_shared_spans_and_events_match_full_reads(store):
    with store.transaction("test") as txn:
        a, b = ops.add(txn, "Job A"), ops.add(txn, "Job B")
    store.add_step(a["id"], "r1", "start")
    store.add_step(a["id"], "r1", "text", "x")
    assert timing.shared_spans(store) == dict(timing.turn_spans(store))
    assert timing.shared_events(store) == store.events()
    step = store.add_step(b["id"], "r2", "start")
    store.add_step(a["id"], "r1", "text", "y", turn=1)
    store.add_step("job:nightly", "r3", "start")   # a job's steps are not a task's turns
    store.update_step(step["id"], {"ok": True})
    with store.transaction("test") as txn:
        ops.add(txn, "Another")
    got = timing.shared_spans(store)
    assert got == dict(timing.turn_spans(store)) and list(got) == list(timing.turn_spans(store))
    assert timing.shared_events(store) == store.events()
    with store.write() as conn:   # erasing an incognito chat deletes its events
        conn.execute("DELETE FROM events WHERE seq = (SELECT min(seq) FROM events)")
    assert timing.shared_events(store) == store.events()


def test_shared_tasks_and_runs_match_full_reads(store):
    """MTD-tclcet: settings_view reads through these; same content and order as store.read() /
    store.runs() after task writes, run writes, a seen change alone and a deleted run."""
    from magictodo.store import save_run

    def same():
        got_t, got_r = timing.shared_tasks(store), timing.shared_runs(store)
        assert got_t == store.read() and list(got_t) == list(store.read())
        assert got_r == store.runs() and list(got_r) == list(store.runs())

    with store.transaction("test") as txn:
        a, b = ops.add(txn, "Job A"), ops.add(txn, "Job B")
    with store.write() as conn:
        save_run(conn, f"{a['id']}@new", {"task": a["id"], "status": "done", "starts": ["2026-11-20T10:00:00"]})
        save_run(conn, f"{b['id']}@new", {"task": b["id"], "status": "running", "starts": ["2026-11-19T10:00:00"]})
    same()
    first = timing.shared_tasks(store)
    first.pop(a["id"])   # the outer dict is the caller's own
    assert a["id"] in timing.shared_tasks(store)
    with store.transaction("test") as txn:
        ops.edit(txn, a["id"], title="Job A2")
    with store.write() as conn:
        save_run(conn, f"{b['id']}@new", {"task": b["id"], "status": "done", "starts": ["2026-11-19T10:00:00"]})
    same()
    assert timing.shared_tasks(store)[a["id"]]["title"] == "Job A2"
    store.set_seen(b["id"], True)
    same()
    with store.write() as conn:   # dispatch_state marks a reply unread without a new rev
        conn.execute("UPDATE runs SET seen = NULL WHERE key = ?", (f"{b['id']}@new",))
    same()
    with store.write() as conn:   # erasing an incognito chat deletes its run
        conn.execute("DELETE FROM runs WHERE key = ?", (f"{a['id']}@new",))
    same()


def test_settings_view_leaves_shared_dicts_alone(store, tmp_path, monkeypatch):
    """settings_view shares parsed tasks and runs between calls (MTD-tclcet), so nothing in it may
    change them."""
    monkeypatch.setenv("MAGICTODO_CONFIG_DIR", str(tmp_path / "cfg"))
    import copy
    from magictodo import dispatch
    from magictodo.store import save_run
    with store.transaction("test") as txn:
        a = ops.add(txn, "Queued job", assignee="claude")
        ops.add(txn, "Step", parent=a["id"], assignee="claude")
    with store.write() as conn:
        save_run(conn, "x@new", {"task": "x", "title": "X", "status": "running", "attempts": 1,
                                 "starts": ["2026-11-19T10:00:00"],
                                 "cwd": "/tmp", "live_usd": 1.5})
    tasks, runs = copy.deepcopy(timing.shared_tasks(store)), copy.deepcopy(timing.shared_runs(store))
    dispatch.settings_view(store)
    assert timing.shared_tasks(store) == tasks and timing.shared_runs(store) == runs


def test_slow_settings_view_logs_its_phases(store, tmp_path, monkeypatch, capsys):
    """MTD-4w3jqx: a settings_view over SLOW_SETTINGS_S prints which phase took the time; a fast one is silent."""
    monkeypatch.setenv("MAGICTODO_CONFIG_DIR", str(tmp_path / "cfg"))
    from magictodo import dispatch
    dispatch.settings_view(store)
    assert "slow settings_view" not in capsys.readouterr().err
    real = dispatch.wait_reasons
    clock = {"t": 0.0}
    monkeypatch.setattr("time.monotonic", lambda: clock["t"])

    def slow_wait(*a, **k):
        clock["t"] += 9.5
        return real(*a, **k)
    monkeypatch.setattr(dispatch, "wait_reasons", slow_wait)
    dispatch.settings_view(store)
    err = capsys.readouterr().err
    assert "slow settings_view 9.5s:" in err and "waiting=9.50" in err and "usage=0.00" in err


def test_minute_refresh_redoes_only_what_moved(store, monkeypatch):
    """Same store version, next minute: tasks, events and the predictor carry over; a live session's
    time moves its own prediction; the result equals a full rebuild."""
    import time as time_mod
    with store.transaction("claude") as txn:   # Claude's own steps (Alex's would go to Claude)
        job = ops.add(txn, "Fix the widget", assignee="claude")
        for i, est in enumerate((4, 1, 2)):
            ops.add(txn, f"Step {i}", parent=job["id"], estimate=est)
    clock = [1_000_000.0]
    monkeypatch.setattr(time_mod, "time", lambda: clock[0])
    monkeypatch.setattr(timing, "live_sessions", lambda s: {job["id"]: at(0)})
    a = timing.cached(store)
    a.now = T0 + dt.timedelta(minutes=5)
    first = timing.open_estimates(a)
    clock[0] += 60
    b = timing.cached(store)
    assert b is not a and b.tasks is a.tasks and b.events is a.events and b._pred is a._pred
    b.now = T0 + dt.timedelta(minutes=9)
    b.__dict__.pop("_act", None)
    called = []
    real = timing.estimates
    monkeypatch.setattr(timing, "estimates", lambda d, ids: (called.append(list(ids)), real(d, ids))[1])
    moved = timing.open_estimates(b)
    assert called == [[job["id"]]]   # only the job whose session time grew
    full = timing.Data(b.tasks, b.events, b.calls, b.spans, now=b.now, live=b.live)
    assert moved == real(full, timing._open_ids(full))
    assert moved[job["id"]]["active_s"] > first[job["id"]]["active_s"]
    assert timing.cached(store) is b   # same minute: kept


def test_a_write_that_finishes_nothing_keeps_the_predictor(store, monkeypatch):
    """An add or edit leaves the samples as they were: the rebuild keeps the predictor and redoes
    only the touched tasks (with their ancestors); a completion is a new sample and redoes all."""
    with store.transaction("claude") as txn:
        job = ops.add(txn, "Fix the widget", assignee="claude")
        s1 = ops.add(txn, "Read the code", parent=job["id"], estimate=3)
        ops.add(txn, "Write the fix", parent=job["id"], estimate=5)
        other = ops.add(txn, "Water the plants", estimate=10)
        done_one = ops.add(txn, "Old chore")
    with store.transaction("web") as txn:
        ops.complete(txn, done_one["id"])
    monkeypatch.setattr(timing, "live_sessions", lambda s: {job["id"]: at(0)})
    a = timing.cached(store)
    timing.open_estimates(a)
    with store.transaction("claude") as txn:
        ops.edit(txn, s1["id"], title="Read the code carefully")
    b = timing.cached(store)
    assert b is not a and b._pred is a._pred and b.tasks[other["id"]] is a.tasks[other["id"]]
    called = []
    real = timing.estimates
    monkeypatch.setattr(timing, "estimates", lambda d, ids: (called.append(sorted(ids)), real(d, ids))[1])
    got = timing.open_estimates(b)
    assert called == [sorted([s1["id"], job["id"]])]
    full = timing.Data(b.tasks, b.events, b.calls, b.spans, now=b.now, live=b.live)
    assert got == real(full, timing._open_ids(full))
    with store.transaction("claude") as txn:
        ops.complete(txn, s1["id"])
    c = timing.cached(store)
    assert getattr(c, "_pred", None) is None   # a new sample: a new predictor
    called.clear()
    timing.open_estimates(c)
    assert len(called) == 1 and other["id"] in called[0]   # all of them
