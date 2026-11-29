"""projects.py: every project with Claude work, each with an ETA range (todo c9qn)."""

import datetime as dt
import json
import os
from pathlib import Path

from magictodo import actions, cli, projects, timing
from magictodo.store import Store

NOW = dt.datetime(2026, 11, 18, 12, 0, tzinfo=dt.timezone.utc)
M = 60.0


def tk(tid, title, status="open", blocked_by=(), parent=None, typ="task"):
    return {"id": tid, "title": title, "status": status, "type": typ, "blocked_by": list(blocked_by),
            "parent": parent, "ask": title.startswith("Ask Alex")}


def view(path, tickets):
    return {"projects": [{"path": path, "rel": projects.rel(path), "tickets": tickets, "hidden": False}]}


def build(store, v):
    return projects.Builder(store, v, timing.Data(store.read(), store.events(), now=NOW), now=NOW)


def test_chain_is_the_longest_blocked_by_path():
    nodes = {"a": (M, 2 * M, 3 * M), "b": (M, 10 * M, 20 * M), "c": (M, M, M), "d": (M, 5 * M, 9 * M)}
    after = {"b": ["a"], "c": ["b"], "d": ["a"]}
    (lo, mid, hi), ids = projects.chain_s(nodes, after)
    assert ids == ["a", "b", "c"] and mid == 13 * M and lo == 3 * M and hi == 24 * M


def test_chain_survives_a_cycle():
    (_, mid, _), ids = projects.chain_s({"a": (M, M, M), "b": (M, M, M)}, {"a": ["b"], "b": ["a"]})
    assert mid == 2 * M and len(ids) == 2


def test_eta_is_a_range_and_never_beats_the_pace():
    work = [(10 * M, 20 * M, 40 * M)] * 6
    e = projects.eta(work, (10 * M, 20 * M, 40 * M), lanes=2, rate=None, now=NOW)
    assert e["low_s"] == 6 * 10 * M / 2 + 6 * projects.GAP_S / 2
    assert e["low_s"] < e["mid_s"] < e["high_s"]
    paced = projects.eta(work, (0, 0, 0), lanes=2, rate=2.0, now=NOW)   # 6 tickets at 2 a day: 3 days
    assert paced["mid_s"] == 3 * 86400 * projects.PACE_LIKELY and paced["high_s"] == 3 * 86400 * projects.PACE_SLOW
    assert paced["low_s"] == e["low_s"]
    assert "days" in paced["text"] and f"likely {projects.dur(paced['mid_s'])}, by " in paced["text"]
    assert projects.eta([], (0, 0, 0), 1, None, NOW) is None
    knobs = projects.eta(work, (0, 0, 0), lanes=2, rate=2.0, now=NOW, gap_s=0, slow=2, likely=1.5)
    assert knobs["low_s"] == 6 * 10 * M / 2 and knobs["mid_s"] == 4.5 * 86400 and knobs["high_s"] == 6 * 86400


def test_pace_counts_from_one_close_and_not_after_now():
    def ev(i, kind, day, title="x"):
        return {"id": i, "type": kind, "time": NOW + dt.timedelta(days=day), "data": {"title": title} if kind == "create" else {}}
    events = [ev("a", "create", -10), ev("b", "create", -10), ev("z", "create", -10, "ZZ test z"),
              ev("a", "close", -2), ev("z", "close", -1), ev("b", "close", 1)]
    rate, n = projects.closes_per_day("", NOW, events)
    assert n == 1 and rate == 1 / projects.RATE_DAYS   # ZZ test and the close after now don't count


def test_range_text_rounds():
    assert projects.range_text(20 * M, 50 * M, NOW) == "20 - 50 min"
    assert projects.range_text(3 * 3600, 5 * 3600, NOW) == "3 - 5 h"
    assert projects.range_text(40 * M, 3 * 3600, NOW) == "40 min - 3 h"
    assert projects.range_text(2 * 86400, 4 * 86400, NOW).startswith("2 - 4 days (by ")


def test_project_counts_chains_and_leaves_waits_out(tmp_path):
    store = Store()
    path = str(tmp_path / "proj")
    tickets = [tk("P-1", "first"), tk("P-2", "second", blocked_by=["P-1"]), tk("P-3", "third", blocked_by=["P-2"]),
               tk("P-4", "Ask Alex: a or b?", status="blocked"), tk("P-5", "after the ask", blocked_by=["P-4"]),
               tk("P-6", "ZZ test do A"), tk("P-7", "an epic", typ="epic")]
    b = build(store, view(path, tickets))
    r = b.project(path, tickets, [])
    assert r["tickets_left"] == 3 and r["ready"] == 1
    assert [c["id"] for c in r["chain"]] == ["P-1", "P-2", "P-3"]
    assert {w["id"]: w["behind"] for w in r["waiting"]} == {"P-4": False, "P-5": True}
    assert not r["worked"] and r["eta"] is None and r["eta_if_worked"]   # nothing set to work a temp folder
    assert any("ETA not worked" in line for line in projects.lines(r))


def test_epic_scope_is_its_descendants_and_their_blockers(tmp_path):
    store = Store()
    path = str(tmp_path / "proj")
    tickets = [tk("E-0", "the epic", typ="epic"), tk("E-1", "kid one", parent="E-0", blocked_by=["X-1"]),
               tk("E-2", "kid two", parent="E-0", blocked_by=["E-1"]), tk("X-1", "outside, blocks a kid"),
               tk("X-2", "unrelated")]
    v = view(path, tickets)
    r = build(store, v).one("E-0")["project"]
    assert r["ticket"] == "E-0" and r["tickets_left"] == 3
    assert [c["id"] for c in r["chain"]] == ["X-1", "E-1", "E-2"]


def test_queued_claude_tasks_make_a_row(tmp_path):
    store = Store()
    folder = tmp_path / "work"
    folder.mkdir()
    tid = actions.add(store, "cli", {"title": "write the report", "assignee": "claude",
                                     "assignee_cwd": str(folder)})[0]["id"]
    v = build(store, {"projects": []}).all()
    row = next(r for r in v["projects"] if r["path"] == str(folder))
    assert [q["task"] for q in row["queued"]] == [tid] and row["worked"] and row["eta"]


def test_cli_and_api(tmp_path, capsys):
    assert cli.main(["projects", "--json"]) == 0
    v = json.loads(capsys.readouterr().out)
    assert "projects" in v and "backlog" in v
    assert cli.main(["projects", "no-such-project-zz"]) == 1

    from fastapi.testclient import TestClient
    from magictodo.server import create_app
    web = tmp_path / "web"
    web.mkdir()
    app = create_app(tmp_path / "data", cfg=tmp_path / "cfg", state=Path(os.environ["MAGICTODO_STATE"]), web=web)
    token = (tmp_path / "cfg" / "token").read_text().strip()
    c = TestClient(app, headers={"Authorization": f"Bearer {token}"})
    assert "projects" in c.get("/api/projects").json()
    assert c.get("/api/projects?all=1").status_code == 200
    assert c.get("/api/projects/no-such-project-zz").status_code == 400


def test_last_active_is_newest_pebble_event_or_now_when_running(tmp_path):
    proj = tmp_path / "proj"
    (proj / ".pebble").mkdir(parents=True)
    ev = lambda i, ty, ts: json.dumps({"issueId": i, "type": ty, "timestamp": ts, "data": {"title": "t"}})
    (proj / ".pebble/issues.jsonl").write_text("\n".join([
        ev("P-1", "create", "2026-11-10T08:00:00.000Z"), ev("P-1", "close", "2026-11-15T09:30:00.000Z"),
        ev("P-2", "create", "2026-11-12T08:00:00.000Z")]) + "\n")
    row = build(Store(), view(str(proj), [tk("P-2", "open one")])).all(every=True)["projects"][0]
    assert row["last_active"].startswith("2026-11-15T09:30")
    assert projects.last_active([], False, NOW) is None
    assert projects.last_active([], True, NOW).startswith("2026-11-18T12:00")


def test_half_picks_running_then_quickest_and_paces_tickets_only():
    """MTD-j1d1uh: half of 4 pieces is 2, the running one first; the pace counts only the tickets."""
    est = {"t1": (60 * M, 60 * M, 60 * M), "t2": (10 * M, 10 * M, 10 * M), "t3": (5 * M,) * 3, "job": (30 * M,) * 3}
    assert projects.half_pick(est, {"job"}) == ["job", "t3"]
    assert projects.half_pick(dict(list(est.items())[:3]), set()) == ["t3", "t2"]   # ceil(1.5) = 2
    h = projects.half_eta(est, {"job"}, {"job"}, {}, 1, 1.0, NOW, gap_s=0)
    assert h["low_s"] == 35 * M and h["mid_s"] == 86400 * projects.PACE_LIKELY and h["high_s"] == 86400 * projects.PACE_SLOW   # 1 ticket at 1/day
    assert projects.half_eta({"a": est["t1"], "b": est["t2"]}, set(), set(), {}, 1, 1.0, NOW) is None


def test_project_eta_has_a_half(tmp_path):
    store = Store()
    path = str(tmp_path / "proj")
    tickets = [tk(f"P-{i}", f"ticket {i}") for i in range(4)]
    r = build(store, view(path, tickets)).project(path, tickets, [])
    half = r["eta_if_worked"]["half"]
    assert half and half["mid_s"] < r["eta_if_worked"]["mid_s"] and half["text"]
    one = build(store, view(path, tickets[:2])).project(path, tickets[:2], [])
    assert one["eta_if_worked"]["half"] is None


def test_open_ask_alex_waits_until_answered(tmp_path):
    """An open, unanswered Ask Alex is Alex's (backlog.is_ready skips it), so it and what is behind
    it are waits, not work (6jfk: most of the backlog week's late ETAs)."""
    live = {"A": tk("A", "Ask Alex: x or y?"), "B": tk("B", "after it", blocked_by=["A"]), "C": tk("C", "plain"),
            "D": {**tk("D", "parked one"), "comments": [{"text": "Parked until the watch is back"}]}}
    assert projects.waiting(live) == {"A", "B", "D"}
    assert projects.waiting(live, {"A"}) == {"D"}   # answered: Claude's work now
    store = Store()
    path = str(tmp_path / "proj")
    r = build(store, view(path, list(live.values()))).project(path, list(live.values()), [])
    assert r["tickets_left"] == 1 and {w["id"]: w["behind"] for w in r["waiting"]} == {"A": False, "B": True, "D": False}
