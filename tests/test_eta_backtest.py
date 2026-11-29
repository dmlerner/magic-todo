"""The Projects ETA backtest (eta_backtest.py, MTD-maf55y): the log replay, when work left, the scoring."""

import datetime as dt
import json

from magictodo import eta_backtest as B, projects, timing

T0 = dt.datetime(2026, 11, 10, tzinfo=dt.timezone.utc)
H = dt.timedelta(hours=1)


def ev(i, kind, h, **data):
    return {"id": i, "type": kind, "time": T0 + h * H, "data": data}


def test_replay_follows_the_log():
    events = [ev("a", "create", 0, title="A", type="task"), ev("b", "create", 0, title="B"),
              ev("b", "update", 1, blockedBy=["a"]), ev("a", "update", 2, status="in_progress"),
              ev("a", "close", 3), ev("b", "delete", 4), ev("x", "update", 4, status="open")]
    play = B.Replay(events)
    s = play.at(T0 + 1.5 * H)
    assert s["b"]["blocked_by"] == ["a"] and s["a"]["status"] == "open"
    assert play.at(T0 + 2.5 * H)["a"]["status"] == "in_progress"
    s = play.at(T0 + 5 * H)
    assert s["a"]["status"] == "closed" and "b" not in s and "x" not in s


def test_work_set_leaves_out_waits_and_what_is_behind_them():
    tickets = {"a": {"title": "Ask Alex: x", "type": "task", "status": "blocked", "blocked_by": []},
               "b": {"title": "B", "type": "task", "status": "open", "blocked_by": ["a"]},
               "c": {"title": "C", "type": "task", "status": "open", "blocked_by": []},
               "e": {"title": "Epic", "type": "epic", "status": "open", "blocked_by": []},
               "z": {"title": "ZZ test", "type": "task", "status": "open", "blocked_by": []},
               "d": {"title": "D", "type": "task", "status": "closed", "blocked_by": []},
               "q": {"title": "Ask Alex: open one", "type": "task", "status": "open", "blocked_by": []}}
    live, waits = B.work_set(tickets)
    assert set(live) == {"a", "b", "c", "q"} and waits == {"a", "b", "q"}


def test_leave_times_count_close_block_and_delete():
    out = B.leave_times([ev("a", "close", 2), ev("b", "update", 1, status="blocked"), ev("b", "update", 3, status="open"),
                         ev("b", "update", 5, status="closed"), ev("c", "delete", 4), ev("d", "update", 1, status="in_progress")])
    assert out["a"] == [T0 + 2 * H] and out["b"] == [T0 + H, T0 + 5 * H] and out["c"] == [T0 + 4 * H] and "d" not in out


def _row(truth_h, censored_h=None, rate=None):
    return {"path": "/p", "project": "p", "at": T0, "work": [(H.total_seconds(),) * 3], "chain": (0.0, 0.0, 0.0),
            "lanes": 1, "rate": rate, "closed": 1, "tickets": 1, "n": 1,
            "truth_s": truth_h * 3600 if truth_h is not None else None,
            "censored_s": censored_h * 3600 if censored_h is not None else None}


def test_score_places_the_truth_and_handles_censoring():
    # One ticket of 1 h plus GAP_S: the range is 1 h 10 min at every end (no pace).
    sc = B.score([_row(0.5), _row(1 + 1 / 6), _row(5), _row(None, censored_h=0.5), _row(None, censored_h=10)], gap_s=600)
    assert [r["where"] for r in sc] == ["early", "inside", "late", "late"]   # the young censored row is dropped
    assert sc[1]["err"] == 0 and sc[3]["err"] is None and sc[3]["over"]
    s = B.summary(sc)
    assert s["n"] == 4 and s["inside"] == 0.25 and s["late"] == 0.5 and s["over_likely"] == 0.5


def test_pace_knobs_move_paced_rows_only():
    paced = _row(24, rate=1.0)   # 1 ticket a day
    a = B.score([paced], slow=1.5)[0]
    b = B.score([paced], slow=3.0, likely=2.0)[0]
    assert a["high_s"] == 1.5 * 86400 and b["high_s"] == 3 * 86400 and b["mid_s"] == 2 * 86400
    assert B.score([_row(24)], slow=3.0)[0]["high_s"] == B.score([_row(24)], slow=1.5)[0]["high_s"]


def test_moments_on_a_project_log(tmp_path):
    """A project whose two chained tickets close over a day: the moments see them open, and the truth
    is when the second closed."""
    root = tmp_path / "proj"
    (root / ".pebble").mkdir(parents=True)
    lines = [{"type": "create", "issueId": "P-aaaa", "timestamp": "2026-11-10T00:00:00Z", "data": {"title": "first", "type": "task"}},
             {"type": "create", "issueId": "P-bbbb", "timestamp": "2026-11-10T00:00:00Z", "data": {"title": "second", "type": "task"}},
             {"type": "update", "issueId": "P-bbbb", "timestamp": "2026-11-10T00:00:01Z", "data": {"blockedBy": ["P-aaaa"]}},
             {"type": "create", "issueId": "P-cccc", "timestamp": "2026-11-10T00:00:00Z", "data": {"title": "warm-up", "type": "task"}},
             {"type": "close", "issueId": "P-cccc", "timestamp": "2026-11-10T01:00:00Z", "data": {}},
             {"type": "close", "issueId": "P-aaaa", "timestamp": "2026-11-10T09:00:00Z", "data": {}},
             {"type": "close", "issueId": "P-bbbb", "timestamp": "2026-11-11T00:00:00Z", "data": {}}]
    (root / ".pebble/issues.jsonl").write_text("".join(json.dumps(x) + "\n" for x in lines))
    data = timing.Data({}, [], [], {})
    rows = B.moments(data, paths=[str(root)], now=T0 + 48 * H, step_h=3)
    first = rows[0]
    assert first["at"] == T0 + 3 * H and first["n"] == 2 and first["truth_s"] == 21 * 3600
    assert first["rate"] == 1 / projects.RATE_DAYS and first["work"] == [projects.DEFAULT_EST] * 2
    assert first["chain"][1] == 2 * projects.DEFAULT_EST[1]
    assert rows[-1]["n"] == 1 and all(r["at"] < T0 + 24 * H for r in rows)   # nothing open after the last close
    # Per ticket (MTD-j1d1uh): when each left, and how many others closed while it sat ready.
    assert first["ids"] == ["P-aaaa", "P-bbbb"] and first["left_s"] == [6 * 3600, 21 * 3600]
    assert first["passed"] == [0, 0] and rows[3]["passed"] == [1]   # P-bbbb sat while P-aaaa closed


def test_passed_over_counts_other_closes_while_ready():
    closes = [(T0 + H, "a"), (T0 + 2 * H, "b"), (T0 + 3 * H, "c")]
    assert B.passed_over(closes, "b", T0, T0 + 3 * H) == 2 and B.passed_over(closes, "b", T0 + H, T0 + 2 * H) == 0


def test_score_half_truth_is_the_half_way_leave():
    """Four 1 h tickets, no pace: half (2 of them) is ready in 2 h 20 min at every end (1 lane, GAP_S 10 min each);
    the second leave is the truth, and a set with fewer than half gone is censored."""
    est = (3600.0,) * 3
    row = {"path": "/p", "project": "p", "at": T0, "ids": list("abcd"), "work": [est] * 4, "after": {}, "running": [False] * 4,
           "lanes": 1, "rate": None, "left_s": [3600.0, 2 * 3600.0 + 1200, 99 * 3600.0, None]}
    sc = B.score_half([row], now=T0 + 200 * H)
    assert sc[0]["where"] == "inside" and sc[0]["truth_s"] == 2 * 3600 + 1200 and sc[0]["high_s"] == 2 * 3600 + 1200
    cens = B.score_half([{**row, "left_s": [3600.0, None, None, None]}], now=T0 + 200 * H)
    assert cens[0]["where"] == "late" and cens[0]["truth_s"] is None
    assert B.score_half([{**row, "ids": list("ab"), "work": [est] * 2}], now=T0 + 200 * H) == []   # under HALF_MIN
