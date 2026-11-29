"""metrics.py (todo v9wm): Claude session numbers from stream-json, the log backfill, the server's
request log and app events, and the reports."""

import json

import pytest
from fastapi.testclient import TestClient

from magictodo import cli, metrics
from magictodo.server import create_app


def msg(mid, ctx, out=10, sub=None, content=(), model="claude-opus-5-5"):
    return {"type": "assistant", "parent_tool_use_id": sub, "session_id": "s1",
            "message": {"id": mid, "model": model, "content": list(content),
                        "usage": {"input_tokens": 2, "cache_read_input_tokens": ctx - 2,
                                  "cache_creation_input_tokens": 0, "output_tokens": out}}}


RESULT = {"type": "result", "subtype": "success", "is_error": False, "result": "Did it.\nSTATUS: done",
          "session_id": "s1", "num_turns": 4, "duration_ms": 9000, "duration_api_ms": 5000,
          "total_cost_usd": 1.5,
          "usage": {"input_tokens": 10, "output_tokens": 300, "cache_read_input_tokens": 9000,
                    "cache_creation_input_tokens": 500, "output_tokens_details": {"thinking_tokens": 40}},
          "modelUsage": {"claude-opus-5-5": {"costUSD": 1.4, "outputTokens": 250, "contextWindow": 1000000},
                         "claude-haiku-5-5": {"costUSD": 0.1, "outputTokens": 50, "contextWindow": 200000}}}

STREAM = [
    {"type": "system", "subtype": "init", "model": "claude-opus-5-5", "session_id": "s1", "cwd": "/x"},
    msg("m1", 20000, content=[{"type": "tool_use", "id": "a1", "name": "Agent",
                               "input": {"subagent_type": "Explore", "description": "find it", "model": "haiku"}}]),
    msg("m1", 20000),   # the same API message again (one event per content block): counted once
    msg("s1m", 5000, out=7, sub="a1", model="claude-haiku-5-5",
        content=[{"type": "tool_use", "id": "b1", "name": "Grep", "input": {}}]),
    msg("m2", 180000, content=[{"type": "tool_use", "id": "t2", "name": "Bash", "input": {"command": "ls"}}]),
    {"type": "system", "subtype": "compact_boundary", "session_id": "s1",
     "compact_metadata": {"trigger": "auto", "pre_tokens": 181000, "post_tokens": 9000}},
    msg("m3", 12000),
    {"type": "rate_limit_event", "rate_limit_info": {"unifiedWindows": {"seven_day": {"utilization": 0.42}}}},
    RESULT,
]


def usage_of(events):
    u = metrics.Usage()
    for e in events:
        u.feed(e)
    return u


def test_usage_reads_context_compactions_subagents_and_models():
    u = usage_of(STREAM)
    r = u.row()
    assert (r["peak_context"], r["final_context"], r["assistant_messages"]) == (180000, 12000, 3)
    assert r["compactions"] == 1 and r["compact_pre_tokens"][0]["pre"] == 181000
    assert r["subagents"] == 1
    sub = r["subagent_detail"][0]
    assert (sub["type"], sub["model"], sub["model_asked"], sub["tool_calls"], sub["output_tokens"]) == \
        ("Explore", "claude-haiku-5-5", "haiku", 1, 7)
    assert r["tools"] == {"Agent": 1, "Grep": 1, "Bash": 1}
    assert (r["cost_usd"], r["output_tokens"], r["thinking_tokens"], r["cache_read_tokens"]) == (1.5, 300, 40, 9000)
    assert r["main_model"] == "claude-opus-5-5" and r["context_window"] == 1000000
    assert u.live_used7d() == 42.0


def test_record_call_and_reports(tmp_path):
    db = tmp_path / "m.db"
    assert metrics.record_call("run", usage_of(STREAM), started="2099-01-01T00:00:00", rc=0, ok=True,
                               key="ab12@new", task="ab12", cwd="/elsewhere", stem="ab12_new-1", path=db)
    # a second write with the same log stem replaces the row, never duplicates it
    metrics.record_call("run", usage_of(STREAM), started="2099-01-01T00:00:00", rc=0, ok=True,
                        task="ab12", stem="ab12_new-1", path=db)
    assert metrics.connect(db).execute("SELECT COUNT(*) FROM claude_calls").fetchone()[0] == 1
    assert metrics.claude_report(days=99999, by="task", path=db)[0]["grp"] == "ab12"
    models = {m["grp"]: m["usd"] for m in metrics.model_report(days=99999, path=db)}
    assert models == {"claude-opus-5-5": 1.4, "claude-haiku-5-5": 0.1}
    assert metrics.top_calls(days=99999, path=db)[0]["peak_ctx"] == 180000


def resumed_result(total, opus_usd, opus_out, out_tok=100):
    return {**RESULT, "total_cost_usd": total, "usage": {**RESULT["usage"], "output_tokens": out_tok},
            "modelUsage": {"claude-opus-5-5": {"costUSD": opus_usd, "outputTokens": opus_out, "contextWindow": 1000000},
                           "claude-haiku-5-5": {"costUSD": 0.1, "outputTokens": 50, "contextWindow": 200000}}}


def test_a_resumed_call_records_its_own_cost_not_the_sessions(tmp_path):
    """MTD-k75sc1: on --resume claude reports the whole session's running total; the row keeps that in
    session_cost_usd and counts only this call's increase (cost and modelUsage)."""
    db = tmp_path / "m.db"
    metrics.record_call("run", metrics.from_result(RESULT), started="2099-01-01T00:00:00", task="ab12",
                        stem="ab12_new-1", path=db)
    u = metrics.from_result(resumed_result(2.0, 1.9, 400))
    metrics.record_call("reply", u, started="2099-01-01T01:00:00", task="ab12", resumed=True,
                        stem="ab12_new-reply1", path=db)
    assert u.own_usd == pytest.approx(0.5)
    rows = [dict(r) for r in metrics.connect(db).execute(
        "SELECT kind, cost_usd, session_cost_usd, model_usage, extra FROM claude_calls ORDER BY started")]
    assert [(r["cost_usd"], r["session_cost_usd"]) for r in rows] == [(1.5, 1.5), (0.5, 2.0)]
    mu = json.loads(rows[1]["model_usage"])
    assert mu == {"claude-opus-5-5": {"costUSD": 0.5, "outputTokens": 150, "contextWindow": 1000000}}   # haiku: no change
    assert "cost_estimated" not in (rows[1]["extra"] or "")
    assert [c["usd"] for c in metrics.call_costs(metrics.dt.datetime(2000, 1, 1), db)] == pytest.approx([1.5, 0.5])
    assert sum(r["usd"] for r in metrics.claude_report(days=99999, path=db)) == pytest.approx(2.0)
    assert {m["grp"]: m["usd"] for m in metrics.model_report(days=99999, path=db)} == {
        "claude-opus-5-5": 1.9, "claude-haiku-5-5": 0.1}


def test_a_resumed_call_with_no_earlier_row_is_estimated_from_its_own_tokens(tmp_path):
    db = tmp_path / "m.db"
    u = usage_of(STREAM)                       # its streamed messages put est_usd well under the reported total
    u.result = {**u.result, "total_cost_usd": 40.0}
    metrics.record_call("reply", u, started="2099-01-01T01:00:00", resumed=True, stem="x_new-reply1", path=db)
    r = metrics.connect(db).execute("SELECT cost_usd, session_cost_usd, extra FROM claude_calls").fetchone()
    assert r["session_cost_usd"] == 40.0 and r["cost_usd"] == pytest.approx(u.est_usd) and 0 < u.est_usd < 1
    assert json.loads(r["extra"])["cost_estimated"] is True


def test_old_databases_are_repaired_once(tmp_path):
    """Rows written before session_cost_usd existed hold claude's reported totals; opening the database adds
    the column and turns each resumed row into its increase over the session's previous one."""
    import sqlite3
    db = tmp_path / "old.db"
    old = sqlite3.connect(db)
    old.executescript(metrics.SCHEMA.replace("    session_cost_usd REAL, -- what claude reported (total_cost_usd): "
                                             "the whole session's running total when resumed\n", ""))
    assert "session_cost_usd" not in {r[1] for r in old.execute("PRAGMA table_info(claude_calls)")}
    mu = lambda usd, out: json.dumps({"claude-opus-5-5": {"costUSD": usd, "outputTokens": out, "contextWindow": 1000000}})
    rows = [("2099-01-01T00:00:00", "s1", 0, 10.0, mu(10.0, 1000), None),
            ("2099-01-01T01:00:00", "s1", 1, 12.5, mu(12.5, 1300), None),
            ("2099-01-01T02:00:00", "s1", 1, 13.0, mu(13.0, 1350), None),
            ("2099-01-01T03:00:00", "s2", 1, 30.0, mu(30.0, 9000), "claude-opus-5-5"),   # no earlier row
            ("2099-01-01T04:00:00", "s3", 0, 2.0, mu(2.0, 10), None)]
    old.executemany("INSERT INTO claude_calls (started, session_id, resumed, cost_usd, model_usage, main_model, "
                    "input_tokens, output_tokens, cache_read_tokens, cache_write_tokens) VALUES (?,?,?,?,?,?,0,1000,0,0)", rows)
    old.commit()
    old.close()
    c = metrics.connect(db)
    got = [(r["cost_usd"], r["session_cost_usd"], json.loads(r["model_usage"])["claude-opus-5-5"]["outputTokens"])
           for r in c.execute("SELECT * FROM claude_calls ORDER BY started")]
    est = 5 * 5 * 1000 / 1e6                   # 1000 output tokens of opus
    assert got == [(10.0, 10.0, 1000), (2.5, 12.5, 300), (0.5, 13.0, 50),
                   (pytest.approx(est), 30.0, round(9000 * (est / 30))), (2.0, 2.0, 10)]
    assert metrics.repair_costs(c) == 0        # idempotent: nothing left to do


def test_a_write_failure_never_raises(tmp_path):
    assert metrics.insert("no_such_table", {"x": 1}, tmp_path / "m.db") is False


@pytest.mark.parametrize("stem, kind, key, task, job, attempt", [
    ("ab12_new-1", "run", "ab12@new", "ab12", None, 1),
    ("ab12_new-2-status", "status", "ab12@new", "ab12", None, 2),
    ("ab12_new-reply3", "reply", "ab12@new", "ab12", None, None),
    ("ab12_new-reply3-status", "status", "ab12@new", "ab12", None, None),
    ("jobzz-a_2026-11-10T162332-0800-1", "job-run", None, None, "zz-a", 1),
    ("jobx_new-1", "run", "jobx@new", "jobx", None, 1),   # a task whose id starts with "job"
])
def test_parse_stem(stem, kind, key, task, job, attempt):
    got = metrics.parse_stem(stem)
    assert (got["kind"], got["task"], got["job"], got["attempt"]) == (kind, task, job, attempt)
    if key:
        assert got["key"] == key


def test_backfill_loads_old_logs_once(tmp_path):
    logs = tmp_path / "logs"
    logs.mkdir()
    (logs / "ab12_new-1.jsonl").write_text("".join(json.dumps(e) + "\n" for e in STREAM) + "not json\n")
    (logs / "ab12_new-1.prompt.md").write_text("do it")
    key = "job:zz-a@2026-11-10T16:23:32-08:00"
    (logs / f"{metrics.stem_key(key)}-1.jsonl").write_text(json.dumps(RESULT) + "\n")
    runs = {"ab12@new": {"task": "ab12", "cwd": "/somewhere", "model": "sonnet"}, key: {"cwd": "/j"}}
    db = tmp_path / "m.db"
    assert metrics.backfill(logs, runs, db) == 2
    assert metrics.backfill(logs, runs, db) == 0
    rows = {r["log_stem"]: dict(r) for r in metrics.connect(db).execute("SELECT * FROM claude_calls")}
    a = rows["ab12_new-1"]
    assert (a["kind"], a["task"], a["cwd"], a["model"], a["prompt_chars"], a["peak_context"]) == \
        ("run", "ab12", "/somewhere", "sonnet", 5, 180000)
    j = rows[f"{metrics.stem_key(key)}-1"]
    assert (j["kind"], j["job"], j["key"], j["cwd"]) == ("job-run", "zz-a", key, "/j")


@pytest.mark.parametrize("ua, device", [
    ("Mozilla/5.0 (Linux; Android 15; Pixel 8 Build/AP; wv) AppleWebKit Mobile Safari", "phone/android-app"),
    ("Mozilla/5.0 (Linux; Android 14; SM-X200) AppleWebKit Chrome Safari", "tablet"),
    ("Mozilla/5.0 (Linux; Android 15; Pixel 8) AppleWebKit Chrome Mobile Safari", "phone"),
    ("Mozilla/5.0 (X11; Linux x86_64) Chrome/130", "desktop"),
    ("curl/8.5", "script"), ("", "?"),
])
def test_device_of(ua, device):
    assert metrics.device_of(ua) == device


@pytest.fixture
def api(tmp_path, monkeypatch):
    monkeypatch.setenv("MAGICTODO_TODAY", "2026-11-09")
    web = tmp_path / "web"
    web.mkdir()
    (web / "index.html").write_text("<h1>hi</h1>")
    app = create_app(tmp_path / "data", cfg=tmp_path / "cfg", state=tmp_path / "state", web=web)
    token = (tmp_path / "cfg" / "token").read_text().strip()
    return TestClient(app, headers={"Authorization": f"Bearer {token}", "User-Agent": "curl/8"})


def test_every_request_is_logged_with_its_route(api):
    api.post("/api/tasks", json={"title": "ZZ test metrics"})
    api.get("/api/tasks/nonesuch")
    api.get("/api/summary", headers={"Authorization": "Bearer wrong"})
    rows = [dict(r) for r in metrics.connect().execute("SELECT * FROM http ORDER BY id")]
    routes = [(r["method"], r["route"], r["status"]) for r in rows]
    assert ("POST", "/api/tasks", 201) in routes
    assert ("GET", "/api/tasks/{name}", 404) in routes or ("GET", "/api/tasks/{name}", 400) in routes
    assert any(r[2] == 401 for r in routes)
    assert all(r["device"] == "script" and r["ms"] >= 0 for r in rows)


def test_app_events_are_recorded_and_reported(api):
    r = api.post("/api/metrics", json={"events": [{"kind": "view", "name": "today", "ts": "t1"},
                                                  {"kind": "view", "name": "claude", "data": {"tab": "running"}},
                                                  {"kind": "bad"}]},
                 headers={"User-Agent": "Mozilla/5.0 (Linux; Android 15; Pixel 8; wv) Mobile"})
    assert r.json() == {"recorded": 2}
    rows = [dict(r) for r in metrics.connect().execute("SELECT * FROM app_events ORDER BY id")]
    assert [(x["kind"], x["name"], x["device"]) for x in rows] == [
        ("view", "today", "phone/android-app"), ("view", "claude", "phone/android-app")]
    assert json.loads(rows[1]["data"]) == {"tab": "running"}
    got = api.get("/api/metrics?days=1").json()
    assert {a["grp"] for a in got["app"]} == {"view today", "view claude"}
    assert api.get("/api/metrics?by=nonsense").status_code == 400


def test_tap_report_groups_by_name_and_screen(api, capsys):
    ev = [{"kind": "tap", "name": "Snooze", "data": {"screen": "today"}}] * 2 + [
        {"kind": "tap", "name": "Snooze", "data": {"screen": "all"}},
        {"kind": "tap", "name": "Add"}, {"kind": "view", "name": "today"}]
    assert api.post("/api/metrics", json={"events": ev}).json() == {"recorded": 5}
    rows = metrics.app_taps()
    assert [(r["tap"], r["screen"], r["taps"]) for r in rows] == [
        ("Snooze", "today", 2), ("Add", "-", 1), ("Snooze", "all", 1)]
    assert api.get("/api/metrics?days=1").json()["taps"][0]["taps"] == 2
    assert cli.main(["metrics", "app"]) == 0
    assert "## Taps" in capsys.readouterr().out


def test_cli_report_and_json(capsys):
    metrics.record_call("route", metrics.from_result(RESULT), started=metrics.now(), rc=0, ok=True,
                        task="ab12", model="haiku")
    assert cli.main(["metrics"]) == 0
    out = capsys.readouterr().out
    assert "## Claude sessions by kind" in out and "route" in out
    assert cli.main(["--json", "metrics", "models"]) == 0
    assert "claude-opus-5-5" in json.loads(capsys.readouterr().out)["Models actually used (subagents included)"][0]["grp"]


def test_usage_report_for_the_settings_card(api, capsys):
    """MTD-1cgsir: one call has cost by kind and project, the costliest tasks with titles, context and the app's use."""
    t = api.post("/api/tasks", json={"title": "ZZ test costly"}).json()
    for kind, cost in (("run", 2.0), ("reply", 1.0)):
        metrics.record_call(kind, metrics.from_result({**RESULT, "total_cost_usd": cost}), started=metrics.now(),
                            rc=0, ok=True, task=t["id"], cwd="/x/life/personal/magic-todo", stem=f"{t['id']}_{kind}")
    metrics.record_call("job-run", metrics.from_result(RESULT), started=metrics.now(), rc=0, ok=True, job="nightly")
    phone = {"User-Agent": "Mozilla/5.0 (Linux; Android 15; Pixel 8) Mobile"}
    api.post("/api/metrics", json={"events": [{"kind": "view", "name": "today"}, {"kind": "view", "name": "today"},
                                              {"kind": "dwell", "name": "today", "data": {"s": 90}},
                                              {"kind": "app", "name": "open"}]}, headers=phone)
    r = api.get("/api/metrics/usage?days=30").json()
    assert r["total"]["calls"] == 3 and r["total"]["usd"] == 4.5
    assert {k["grp"] for k in r["kinds"]} == {"run", "reply", "job-run"}
    top = r["sessions"][0]
    assert (top["task"], top["calls"], top["usd"], top["title"]) == (t["id"], 2, 3.0, "ZZ test costly")
    assert r["sessions"][1]["job"] == "nightly" and r["sessions"][1]["title"] is None
    assert r["screens"] == [{"name": "today", "views": 2, "devices": 1, "minutes": 1.5}]
    dev = {d["device"]: d for d in r["devices"]}
    assert "script" not in dev and dev["phone"]["views"] == 2 and dev["phone"]["opens"] == 1 and dev["phone"]["requests"] >= 1
    assert cli.main(["metrics", "usage"]) == 0
    assert "## Costliest tasks and jobs" in capsys.readouterr().out
