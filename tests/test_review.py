"""The weekly review (magictodo/review.py, docs/review.md): history summary, suggestions as tasks
in list `review`, ticking applies (ops.apply_review), archiving dismisses. A fabricated history
in a temp data dir; Claude is faked."""

import datetime as dt
import json

import pytest

from magictodo import actions, ops, review
from magictodo.store import Store

D0 = dt.date(2026, 6, 1)
TODAY = dt.date(2026, 11, 22)


@pytest.fixture
def store(tmp_path):
    return Store(tmp_path / "data")


def add(s, title, **kw):
    with s.transaction("test") as txn:
        return ops.add(txn, title, today=kw.pop("today", D0), **kw)


def tick(s, tid, on):
    with s.transaction("test") as txn:
        ops.complete(txn, tid, at=on, today=on)


def fabricate(s):
    """Toilets every 3w but done every ~5w; a one-off 60 days overdue; a fresh one-off; a Claude task."""
    toilets = add(s, "ZZ test clean toilets", repeat=ops.make_repeat("3w"), list="house")
    for days in (0, 35, 70, 106, 140):
        tick(s, toilets["id"], D0 + dt.timedelta(days=days))
    gate = add(s, "ZZ test fix the gate", due=(TODAY - dt.timedelta(days=60)).isoformat())
    fresh = add(s, "ZZ test fresh thing", due=(TODAY - dt.timedelta(days=2)).isoformat())
    bot = add(s, "ZZ test claude job", assignee="claude", due=(TODAY - dt.timedelta(days=90)).isoformat())
    return toilets, gate, fresh, bot


def fake_claude(monkeypatch, suggestions):
    calls = []

    def run(prompt, model_name):
        calls.append(prompt)
        return {"ok": True, "text": json.dumps({"suggestions": suggestions}), "error": None, "cost": 0.01}
    monkeypatch.setattr(review, "run_claude", run)
    return calls


def test_gather_summarises_history(store):
    toilets, gate, fresh, bot = fabricate(store)
    c = review.gather(store.read(), store.events(), TODAY)
    rep = {r["id"]: r for r in c["repeating"]}
    t = rep[toilets["id"]]
    assert t["every"] == "3w" and t["completions"] == 5
    assert t["median_gap_days"] == 35
    assert t["late_days"][1:] == [14, 14, 15, 13]        # due 3w after each completion, done ~5w after
    ids = {r["id"] for r in c["oneoffs"]}
    assert gate["id"] in ids and fresh["id"] not in ids and bot["id"] not in ids


def test_suggestions_become_review_tasks_and_ticking_applies(store, monkeypatch):
    toilets, gate, fresh, bot = fabricate(store)
    sent = []
    monkeypatch.setattr(review, "notify", lambda msg, title, **kw: sent.append((title, msg, kw)))
    calls = fake_claude(monkeypatch, [
        {"op": "every", "task": toilets["id"], "every": "5 weeks", "title": "Toilets: done every ~5w. Change to 5w?",
         "why": "Median 35 days between cleanings."},
        {"op": "archive", "task": gate["id"], "title": "Fix the gate: 60 days overdue. Archive?", "why": "60 days."},
        {"op": "archive", "task": bot["id"], "title": "Not a candidate"},          # Claude's work: refused
        {"op": "someday", "task": toilets["id"], "title": "Duplicate target"},     # second for one task
        {"op": "delete", "task": gate["id"], "title": "Unknown op"},
    ])
    rec = review.review(store, today=TODAY)
    assert "ZZ test clean toilets" in calls[0]
    assert [a["title"] for a in rec["added"]] == ["Toilets: done every ~5w. Change to 5w?",
                                                  "Fix the gate: 60 days overdue. Archive?"]
    assert len(rec["skipped"]) == 3
    assert sent and sent[0][0] == "Weekly to-do review" and "2 suggestions" in sent[0][1]
    tasks = store.read()
    sug = {t["review"]["op"]: t for t in tasks.values() if t.get("review")}
    assert sug["every"]["list"] == "review" and sug["every"]["review"]["every"] == "5w"
    assert "Tick to apply" in sug["every"]["notes"] and "Archive to dismiss" in sug["every"]["notes"]

    # Ticking applies; the interval change reschedules from the last completion.
    actions.complete(store, "web", sug["every"]["id"], today=TODAY)
    t = store.read()[toilets["id"]]
    assert t["repeat"]["every"] == "5w"
    assert t["due"] == (D0 + dt.timedelta(days=140 + 35)).isoformat()
    ev = [e for e in store.events() if e["op"] == "done" and e["task"] == sug["every"]["id"]][-1]
    assert "5w" in ev["review_applied"]

    # Undoing the tick undoes the change too.
    actions.undo(store, "web", sug["every"]["id"])
    assert store.read()[toilets["id"]]["repeat"]["every"] == "3w"

    # Archiving dismisses: the gate is untouched and not suggested again next week.
    actions.archive(store, "web", sug["archive"]["id"])
    assert not store.read()[gate["id"]]["archived"]
    fake_claude(monkeypatch, [{"op": "archive", "task": gate["id"], "title": "Gate again"}])
    rec2 = review.review(store, today=TODAY + dt.timedelta(days=7))
    assert rec2["added"] == [] and "dismissed" in rec2["skipped"][0]
    assert sent[-1][1] == "Nothing looks stale this week."


def test_open_suggestion_target_is_left_alone(store, monkeypatch):
    toilets, gate, *_ = fabricate(store)
    monkeypatch.setattr(review, "notify", lambda *a, **k: None)
    fake_claude(monkeypatch, [{"op": "archive", "task": gate["id"], "title": "Gate: archive?"}])
    review.review(store, today=TODAY)
    calls = fake_claude(monkeypatch, [{"op": "due", "task": gate["id"], "due": "2026-12-01", "title": "Gate: Dec 1?"}])
    rec = review.review(store, today=TODAY)
    assert rec["added"] == [] and "Gate: archive?" in calls[0]


def test_apply_review_ops(store):
    gate = add(store, "ZZ test gate", due="2026-09-01")
    hvac = add(store, "ZZ test hvac", repeat=ops.make_repeat("3m"))
    cases = [
        ({"op": "due", "task": gate["id"], "due": "2026-11-30"}, lambda t: t[gate["id"]]["due"] == "2026-11-30"),
        ({"op": "someday", "task": gate["id"]}, lambda t: t[gate["id"]]["priority"] == "low" and t[gate["id"]]["due"] is None),
        ({"op": "someday", "task": hvac["id"]}, lambda t: t[hvac["id"]]["priority"] is None),   # repeats: refused
        ({"op": "archive", "task": gate["id"]}, lambda t: t[gate["id"]]["archived"]),
    ]
    for action, ok in cases:
        with store.transaction("test") as txn:
            s = ops.add(txn, "ZZ test suggestion", list="review", extra={"review": action})
        actions.complete(store, "web", s["id"], today=TODAY)
        assert ok(store.read()), action


def test_check_review_rejects_bad_input(store):
    gate = add(store, "ZZ test gate")
    with store.transaction("test") as txn:
        for bad in ({"op": "every", "task": gate["id"], "every": "3w"},          # doesn't repeat
                    {"op": "due", "task": gate["id"], "due": "2020-01-01"},     # past
                    {"op": "archive", "task": "nope"}):
            with pytest.raises((ops.TodoError, ValueError)):
                ops.check_review(txn, bad, TODAY)


def test_parse_suggestions_tolerates_fences():
    assert review.parse_suggestions('```json\n{"suggestions": [{"op": "archive"}]}\n```') == [{"op": "archive"}]
    with pytest.raises(ValueError):
        review.parse_suggestions("I have no suggestions.")


def test_claude_gets_no_tools():
    cmd = review.claude_command("p", "haiku")
    assert cmd[cmd.index("--tools") + 1] == "" and "--max-turns" in cmd
