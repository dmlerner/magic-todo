"""magictodo/offline.py, its routes and `todo offline` (docs/offline-log.md). Temp data only; claude, pb,
journalctl and tailscale are never run: every outside call is replaced."""

import datetime as dt
import json

import pytest
from fastapi.testclient import TestClient

from magictodo import cli, metrics, offline
from magictodo.model import NotFound, TodoError
from magictodo.server import create_app
from magictodo.store import Store

T0 = "2026-11-25T10:00:00.000Z"


@pytest.fixture
def store(tmp_path):
    return Store(tmp_path / "data")


def spell(eid="aaaaaa01", started=T0, ended="2026-11-25T10:00:20.000Z", **kw):
    return {"id": eid, "started": started, "ended": ended, "method": "GET", "path": "/tasks", "failure": "network",
            "online": True, "visibility": "visible", "via": "fetch", "build": "abc", **kw}


NO_EVIDENCE = {"journal": lambda ev: {"restart_seen": False}}


def fake_ask(answer):
    calls = []

    def ask(prompt):
        calls.append(prompt)
        return {"text": json.dumps(answer(prompt) if callable(answer) else answer), "cost": 0}
    ask.calls = calls
    return ask


def results(*rows):
    return {"results": [{"id": i, "verdict": v, "reason": r, "title": t, "same_as": s} for i, v, r, t, s in rows]}


def tickets_fake():
    filed, commented = [], []
    return {"tickets": lambda: [], "file": lambda title, text: filed.append((title, text)) or "MTD-new001",
            "comment": lambda tid, text: commented.append((tid, text)), "filed": filed, "commented": commented}


def run(store, ids, ask, tk=None, hold=lambda: None):
    tk = tk or tickets_fake()
    return offline.analyze_events(store, ids, ask=ask, hold=hold, collectors=NO_EVIDENCE,
                                  tickets=tk["tickets"], file=tk["file"], comment=tk["comment"])


def test_insert_is_idempotent_and_fills_in_the_end(store):
    open_spell = spell(ended=None)
    assert offline.insert_events(store, "phone", [open_spell])["accepted"] == ["aaaaaa01"]
    e = offline.get_event(store, "aaaaaa01")
    assert e["ended"] is None and e["duration_s"] is None and e["device"] == "phone"
    assert e["detail"]["failure"] == "network" and e["detail"]["via"] == "fetch"
    offline.insert_events(store, "phone", [spell()])
    offline.insert_events(store, "phone", [spell()])   # again: still one row
    e = offline.get_event(store, "aaaaaa01")
    assert e["duration_s"] == 20 and len(offline.list_events(store)["events"]) == 1


def test_insert_skips_malformed_events(store):
    out = offline.insert_events(store, "phone", [{"id": "x", "started": T0}, {"id": "bbbbbb02", "started": "nope"}, "junk", spell()])
    assert out["accepted"] == ["aaaaaa01"] and len(out["rejected"]) == 3
    with pytest.raises(TodoError):
        offline.insert_events(store, "phone", {"id": "x"})


def test_list_is_newest_first_and_the_button_lasts_seven_days(store):
    offline.insert_events(store, "phone", [spell("aaaaaa01"), spell("bbbbbb02", started="2026-11-25T11:00:00Z", ended=None)])
    now = offline.parse_time(offline.get_event(store, "aaaaaa01")["created"])
    ev = offline.list_events(store, now=now + dt.timedelta(days=6, hours=23))["events"]
    assert [e["id"] for e in ev] == ["bbbbbb02", "aaaaaa01"] and all(e["analyze_now"] for e in ev)
    late = offline.list_events(store, now=now + dt.timedelta(days=7, minutes=1))["events"]
    assert not any(e["analyze_now"] for e in late)
    # a tap re-arms it, even on an old row, and an analyzed one keeps its button
    with store.write() as conn:
        conn.execute("UPDATE offline_events SET touched_at = ? WHERE id = 'aaaaaa01'", (offline._stamp(now + dt.timedelta(days=6)),))
    late = {e["id"]: e for e in offline.list_events(store, now=now + dt.timedelta(days=7, minutes=1))["events"]}
    assert late["aaaaaa01"]["analyze_now"] and not late["bbbbbb02"]["analyze_now"]


def test_not_a_bug_is_stored_and_no_ticket(store):
    offline.insert_events(store, "phone", [spell(online=False)])
    ask, tk = fake_ask(results(("aaaaaa01", "not_bug", "The phone had no network.", None, None))), tickets_fake()
    res = run(store, ["aaaaaa01"], ask, tk)
    assert res[0]["status"] == "done" and not tk["filed"] and not tk["commented"]
    e = offline.get_event(store, "aaaaaa01")
    assert (e["verdict"], e["reason"], e["ticket"], e["analyzing"]) == ("not_bug", "The phone had no network.", None, False)
    assert e["analyzed_at"] and '"online": false' in ask.calls[0]


def test_bug_files_one_ticket_and_a_second_with_the_same_cause_comments(store):
    offline.insert_events(store, "phone", [spell("aaaaaa01"), spell("bbbbbb02", started="2026-11-25T10:05:00Z", ended="2026-11-25T10:05:30Z")])
    tk = tickets_fake()
    ask = fake_ask(results(("aaaaaa01", "bug", "Server up, others got through.", "Phone requests fail while server is up", None),
                           ("bbbbbb02", "bug", "Same again.", "Phone requests fail while server is up", None)))
    res = run(store, ["aaaaaa01", "bbbbbb02"], ask, tk)
    assert len(res) == 1 and len(ask.calls) == 1, "events 5 minutes apart share one claude call"
    assert [t for t, _ in tk["filed"]] == ["Phone requests fail while server is up"] and not tk["commented"]
    assert {offline.get_event(store, i)["ticket"] for i in ("aaaaaa01", "bbbbbb02")} == {"MTD-new001"}
    # later, a new spell with the same cause: a comment on the open ticket
    offline.insert_events(store, "phone", [spell("cccccc03", started="2026-11-26T10:00:00Z", ended="2026-11-26T10:00:10Z")])
    tk2 = tickets_fake()
    tk2["tickets"] = lambda: [{"id": "MTD-new001", "title": "Offline alert: Phone requests fail while server is up"}]
    run(store, ["cccccc03"], fake_ask(results(("cccccc03", "bug", "Again.", "x", "MTD-new001"))), tk2)
    assert not tk2["filed"] and tk2["commented"][0][0] == "MTD-new001"
    assert offline.get_event(store, "cccccc03")["ticket"] == "MTD-new001"


def test_same_as_an_unknown_ticket_files_a_new_one(store):
    offline.insert_events(store, "phone", [spell()])
    tk = tickets_fake()
    run(store, ["aaaaaa01"], fake_ask(results(("aaaaaa01", "bug", "r", "t", "MTD-made-up"))), tk)
    assert tk["filed"] and not tk["commented"]


def test_failures_keep_the_event_for_the_next_run(store):
    offline.insert_events(store, "phone", [spell()])
    res = run(store, ["aaaaaa01"], fake_ask({"nonsense": 1}))
    assert res[0]["status"] == "error"
    e = offline.get_event(store, "aaaaaa01")
    assert e["verdict"] is None and "analysis failed" in e["reason"] and not e["analyzing"]
    held = run(store, ["aaaaaa01"], fake_ask({}), hold=lambda: "plan usage limit")
    assert held[0]["status"] == "held" and offline.get_event(store, "aaaaaa01")["verdict"] is None
    assert offline.pending_ids(store) == ["aaaaaa01"]


def test_pending_takes_ended_or_old_events_and_groups_by_ten_minutes(store):
    now = offline.parse_time("2026-11-25T12:00:00Z")
    offline.insert_events(store, "phone", [
        spell("aaaaaa01", started="2026-11-25T10:00:00Z", ended="2026-11-25T10:00:05Z"),
        spell("bbbbbb02", started="2026-11-25T10:08:00Z", ended="2026-11-25T10:09:00Z"),
        spell("cccccc03", started="2026-11-25T10:30:00Z", ended="2026-11-25T10:31:00Z"),
        spell("dddddd04", started="2026-11-25T11:55:00Z", ended=None),    # open and recent: wait
        spell("eeeeee05", started="2026-11-25T08:00:00Z", ended=None),    # open for hours: counts
    ])
    pend = offline.pending_ids(store, now)
    assert pend == ["eeeeee05", "aaaaaa01", "bbbbbb02", "cccccc03"]
    assert offline.groups(store, pend) == [["eeeeee05"], ["aaaaaa01", "bbbbbb02"], ["cccccc03"]]
    # analyzed ones are not pending
    run(store, ["cccccc03"], fake_ask(results(("cccccc03", "not_bug", "r", None, None))))
    assert "cccccc03" not in offline.pending_ids(store, now)


def test_evidence_failures_do_not_stop_the_analysis(store):
    offline.insert_events(store, "phone", [spell()])
    ev = offline.get_event(store, "aaaaaa01")
    out = offline.evidence(ev, {"boom": lambda e: 1 / 0, "ok": lambda e: {"a": 1}})
    assert out["ok"] == {"a": 1} and "ZeroDivisionError" in out["boom"]["error"]


def test_requests_evidence_reads_metrics_and_ignores_uploads(store):
    offline.insert_events(store, "phone", [spell()])
    ev = offline.get_event(store, "aaaaaa01")
    t = offline.parse_time(T0)
    for secs, dev, status, path in [(10, "desktop", 200, "/api/tasks"), (12, "desktop", 502, "/api/tasks"),
                                    (15, "phone", 200, "/api/offline-events"), (3000, "desktop", 200, "/api/tasks")]:
        metrics.record_http(method="GET", route=path, path=path, status=status, ms=5, device=dev)
        metrics.connect().execute("UPDATE http SET ts = ? WHERE id = (SELECT MAX(id) FROM http)",
                                  ((t + dt.timedelta(seconds=secs)).astimezone().isoformat(timespec="milliseconds"),))
    out = offline.requests_evidence(ev)
    assert out["total"] == 2 and out["by_device"][0]["device"] == "desktop" and out["by_device"][0]["errors_5xx"] == 1
    assert out["same_device"] is None
    assert out["latency"]["n"] == 2 and out["latency"]["over_10s"] == 0 and out["latency"]["longest_stall_s"] == 0


def test_latency_sees_a_slow_server_and_a_stall():
    """todo z2u09l: no 5xx, no restart, but requests took 30-90 s and nothing finished for 70 s."""
    t = offline.parse_time(T0)
    at = lambda s: (t + dt.timedelta(seconds=s)).astimezone().isoformat(timespec="milliseconds")  # noqa: E731
    reqs = [(at(0), 200, "GET", "/api/settings", "desktop"), (at(5), 300, "GET", "/api/tasks", "desktop"),
            # in flight from 2 s to 90 s: the stretch 5 s -> 75 s with no completion is a stall
            (at(75), 100, "POST", "/api/metrics", "desktop"), (at(90), 88_000, "GET", "/api/timing", "desktop"),
            (at(200), 50, "GET", "/api/settings", "desktop")]   # 90 s -> 200 s: quiet, nothing in flight
    out = offline.latency(reqs)
    assert out["n"] == 5 and out["max_ms"] == 88_000 and out["over_10s"] == 1
    assert out["longest_stall_s"] == 70 and out["stall_from"] == offline._stamp(offline.parse_time(at(5)))
    assert out["slowest"][0]["req"] == "GET /api/timing"
    assert offline.latency([]) == {"n": 0}


def test_parse_answer_needs_every_id():
    with pytest.raises(ValueError):
        offline.parse_answer(json.dumps(results(("a", "bug", "r", "t", None))), ["a", "b"])
    ok = offline.parse_answer("sure: " + json.dumps(results(("a", "Not-Bug", "r", None, None))), ["a"])
    assert ok["a"]["verdict"] == "not_bug"


# --- routes -----------------------------------------------------------------------------------------

def client(tmp_path):
    app = create_app(tmp_path / "data", cfg=tmp_path / "cfg", state=tmp_path / "state")
    return TestClient(app, headers={"Authorization": "Bearer " + (tmp_path / "cfg" / "token").read_text().strip(),
                                    "User-Agent": "Mozilla/5.0 (Linux; Android 14; Pixel 8) Mobile"})


def test_routes_upload_list_analyze(tmp_path, monkeypatch):
    c = client(tmp_path)
    r = c.post("/api/offline-events", json={"events": [spell(), spell("bbbbbb02", ended=None)]})
    assert r.status_code == 200 and r.json()["accepted"] == ["aaaaaa01", "bbbbbb02"]
    assert c.post("/api/offline-events", json={"events": [spell()]}).json()["accepted"] == ["aaaaaa01"]   # again
    assert c.post("/api/offline-events", json={"events": "x"}).status_code == 400
    rows = c.get("/api/offline-events").json()["events"]
    assert len(rows) == 2 and rows[0]["device"] == "phone" and all(x["analyze_now"] for x in rows)
    started = []
    monkeypatch.setattr(offline, "analyze_group", lambda store, ids, **kw: started.append(ids))
    row = c.post("/api/offline-events/aaaaaa/analyze").json()   # a unique prefix is enough
    assert row["id"] == "aaaaaa01" and row["analyzing"] is True and row["touched_at"]
    assert c.post("/api/offline-events/nope1234/analyze").status_code == 404
    # the analysis runs in a thread; wait for it
    import time
    for _ in range(100):
        if started:
            break
        time.sleep(0.02)
    assert started == [["aaaaaa01"]]


def test_analyze_taps_are_counted_by_one_query(tmp_path, monkeypatch):
    """docs/offline-log.md: the tap count is the http table's POST rows for the analyze route template."""
    monkeypatch.setattr(offline, "analyze_group", lambda *a, **k: None)
    c = client(tmp_path)
    c.post("/api/offline-events", json={"events": [spell()]})
    c.post("/api/offline-events/aaaaaa01/analyze")
    c.post("/api/offline-events/aaaaaa01/analyze")
    n = metrics.connect().execute("SELECT COUNT(*) FROM http WHERE method = 'POST' AND route = '/api/offline-events/{eid}/analyze'"
                                  " AND status = 200").fetchone()[0]
    assert n == 2


# --- the command ------------------------------------------------------------------------------------

def test_cli_list_and_analyze(tmp_path, capsys, monkeypatch):
    c = client(tmp_path)
    c.post("/api/offline-events", json={"events": [spell()]})
    assert cli.main(["--json", "offline"]) == 0
    body = json.loads(capsys.readouterr().out)
    assert body == c.get("/api/offline-events").json() or body["events"][0]["id"] == "aaaaaa01"
    assert cli.main(["offline"]) == 0 and "aaaaaa01" in capsys.readouterr().out

    seen = []
    monkeypatch.setattr(offline, "_hold", lambda: None)
    monkeypatch.setattr(offline, "open_tickets", lambda: [])
    monkeypatch.setattr(offline, "COLLECTORS", NO_EVIDENCE)
    monkeypatch.setattr(offline, "_ask", lambda p: seen.append(p) or {"text": json.dumps(results(("aaaaaa01", "not_bug", "r", None, None)))})
    assert cli.main(["--json", "offline", "analyze", "--pending"]) == 0
    assert json.loads(capsys.readouterr().out)["results"][0]["status"] == "done" and len(seen) == 1
    assert cli.main(["offline", "analyze", "--pending"]) == 0 and "Nothing to analyze" in capsys.readouterr().out
    assert cli.main(["offline", "analyze", "aaaaaa"]) == 0 and len(seen) == 2    # re-analysing is allowed
    assert cli.main(["offline", "analyze"]) == 1
    capsys.readouterr()
