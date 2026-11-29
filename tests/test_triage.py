"""todo triage (magictodo/triage.py, docs/triage.md): the backlog (unread Claude results, tasks waiting on
Alex, chats with an unread reply) judged once by a faked Claude, the tier written to priority, Alex's own
priorities left alone, the Catch up view seeded by migration 23 and the Claude view's Unread kept chat-free by 24."""

import datetime as dt
import json
import sqlite3

import pytest

from magictodo import actions, dispatch, ops, review, savedviews, triage
from magictodo.store import Store

TODAY = dt.date(2026, 11, 25)


@pytest.fixture
def store(tmp_path):
    return Store(tmp_path / "data")


def job(s, title, result="Done.", seen=False, priority=None):
    """A top-level Claude task with a finished run (and a step subtask that never counts)."""
    with s.transaction("test") as txn:
        t = ops.add(txn, title, assignee="claude", priority=priority, today=TODAY)
        ops.add(txn, "Step one", parent=t["id"], today=TODAY)
        ops.edit(txn, t["id"], assignee_result=result, today=TODAY)
        ops.complete(txn, t["id"], today=TODAY)
    key = f"{t['id']}@new"
    with dispatch.state_lock(s) as box:
        box["state"]["runs"][key] = {"task": t["id"], "title": title, "status": "done", "attempts": 1,
                                     "starts": ["2026-11-25T10:00:00"], "result": result,
                                     "finished": "2026-11-25T10:05:00"}
    if seen:
        s.set_seen(t["id"], True)
    return t


def waiting(s, title):
    with s.transaction("test") as txn:
        return ops.add(txn, title, tags=["needs-alex"], today=TODAY)


def fake(monkeypatch, tiers):
    calls = []

    def run(prompt, model_name, *, system=review.SYSTEM, kind="review"):
        calls.append(prompt)
        ids = [ln.split(" | ")[0] for ln in prompt.splitlines()[1:]]
        items = [{"id": i, "tier": tiers.get(i, "normal"), "why": "because"} for i in ids]
        return {"ok": True, "text": json.dumps({"items": items}), "error": None}
    monkeypatch.setattr(review, "run_claude", run)
    return calls


def test_backlog_is_unread_results_and_tasks_waiting(store):
    a = job(store, "ZZ plumber quote", result="Called them.\n\n**For you:** pick a day")
    job(store, "ZZ read already", seen=True)
    w = waiting(store, "ZZ reply to landlord")
    items = {i["id"]: i for i in triage.backlog(store, TODAY)}
    assert set(items) == {a["id"], w["id"]}
    assert items[a["id"]]["state"] == "unread" and items[a["id"]]["for_you"] == "pick a day"
    assert items[w["id"]]["state"] == "needs you" and items[w["id"]]["tags"] == []


def test_judged_once_and_written_to_priority(store, monkeypatch):
    people = job(store, "ZZ plumber quote")
    toy = job(store, "ZZ watch face tweak", priority="high")   # a Claude session called it important
    chore = job(store, "ZZ mow plan", priority="low")
    calls = fake(monkeypatch, {people["id"]: "important", toy["id"]: "someday"})
    r = triage.triage(store, today=TODAY)
    assert r["judged"] == 3 and not r["errors"] and len(calls) == 1
    tasks = store.read()
    assert tasks[people["id"]]["priority"] == "high"
    assert tasks[toy["id"]]["priority"] == "low"
    assert tasks[chore["id"]]["priority"] is None          # normal clears what a session set
    assert [i["tier"] for i in r["items"]] == ["important", "normal", "someday"]
    assert triage.verdicts(store)[chore["id"]]["tier"] == "normal"
    again = triage.triage(store, today=TODAY)
    assert again["asked"] == 0 and len(calls) == 1          # nothing is judged twice


def test_priority_set_by_hand_is_left_alone(store, monkeypatch):
    mine = job(store, "ZZ piano thing")
    actions.edit(store, "web", mine["id"], {"priority": "high"})
    fake(monkeypatch, {mine["id"]: "someday"})
    r = triage.triage(store, today=TODAY)
    assert r["asked"] == 0 and store.read()[mine["id"]]["priority"] == "high"


def test_dry_run_changes_nothing(store, monkeypatch):
    t = job(store, "ZZ plumber quote")
    fake(monkeypatch, {t["id"]: "important"})
    r = triage.triage(store, today=TODAY, dry_run=True)
    assert r["items"][0]["tier"] == "important"
    assert store.read()[t["id"]]["priority"] is None and triage.verdicts(store) == {}


def test_read_someday_keeps_ones_that_ask_something(store, monkeypatch):
    quiet = job(store, "ZZ toy one")
    asks = job(store, "ZZ toy two", result="Built it.\n\n**For you:** try it on the watch")
    fake(monkeypatch, {quiet["id"]: "someday", asks["id"]: "someday"})
    r = triage.triage(store, today=TODAY, read_someday=True)
    assert r["marked_read"] == [quiet["id"]]
    assert [i["id"] for i in triage.backlog(store, TODAY)] == [asks["id"]]


def test_failed_claude_is_reported(store, monkeypatch):
    job(store, "ZZ something")
    monkeypatch.setattr(review, "run_claude", lambda *a, **k: {"ok": False, "text": "", "error": "timed out"})
    r = triage.triage(store, today=TODAY)
    assert r["errors"] == ["timed out"] and r["judged"] == 0 and triage.verdicts(store) == {}


def test_catchup_view_is_seeded_by_migration(tmp_path):
    s = Store(tmp_path / "d")
    assert savedviews.find(s, "catchup")["sections"][0]["query"] == "needs:me p:high"
    con = sqlite3.connect(s.db_path)
    con.execute("DELETE FROM saved_views WHERE slug = 'catchup'")
    con.execute("PRAGMA user_version = 22")
    con.commit()
    con.close()
    assert savedviews.find(Store(tmp_path / "d"), "catchup")["name"] == "Catch up"


def chat_with_reply(s, title, reply, seen=False):
    """A chat (todo k6q2) whose first turn finished with `reply`: open, Claude's, no assignee_result."""
    with s.transaction("test") as txn:
        t = ops.add(txn, title, assignee="claude", today=TODAY, extra={"chat": {"about": None}})
    with dispatch.state_lock(s) as box:
        box["state"]["runs"][f"{t['id']}@new"] = {"task": t["id"], "title": title, "status": "done", "attempts": 1,
                                                  "starts": ["2026-11-25T11:00:00"], "result": reply,
                                                  "finished": "2026-11-25T11:01:00", "outcome": "chat"}
    if seen:
        s.set_seen(t["id"], True)
    return t


def test_chats_with_an_unread_reply_are_in_the_backlog(store, monkeypatch):
    """todo 4v87: a chat's unread reply is backlog too, judged on the reply, and reading it takes it out."""
    c = chat_with_reply(store, "ZZ chat about the dentist", "**Call Dr. Lee by Friday.** The quote is $400.")
    chat_with_reply(store, "ZZ chat already read", "Sure.", seen=True)
    items = {i["id"]: i for i in triage.backlog(store, TODAY)}
    assert set(items) == {c["id"]}
    assert items[c["id"]]["state"] == "chat" and "Call Dr. Lee" in items[c["id"]]["gist"]
    calls = fake(monkeypatch, {c["id"]: "important"})
    triage.triage(store, today=TODAY)
    assert "ZZ chat about the dentist" in calls[0] and "chat" in calls[0]
    assert store.read()[c["id"]]["priority"] == "high"
    assert savedviews.find(store, "catchup")["sections"][1]["query"] == "is:unread p:high"
    from magictodo import engine
    rows = {x["name"]: [r["id"] for r in x["rows"]] for x in engine.items(store, savedviews.find(store, "catchup"), TODAY)["sections"]}
    assert rows["Important: to read"] == [c["id"]]   # the app's Catch up view shows it
    claude = engine.items(store, savedviews.find(store, "claude"), TODAY)["sections"]
    assert all(c["id"] not in [r["id"] for r in x["rows"]] for x in claude)   # the Claude tab doesn't
    store.set_seen(c["id"], True)
    assert triage.backlog(store, TODAY) == []


def test_claude_unread_section_keeps_chats_out_after_migration(tmp_path):
    s = Store(tmp_path / "d")
    savedviews.find(s, "claude")   # opens (creates) the database
    con = sqlite3.connect(s.db_path)
    con.execute("UPDATE saved_views SET sections = replace(sections, '\"is:unread -is:chat\"', '\"is:unread\"') "
                "WHERE slug = 'claude'")
    con.execute("PRAGMA user_version = 23")
    con.commit()
    con.close()
    secs = savedviews.find(Store(tmp_path / "d"), "claude")["sections"]
    assert [x["query"] for x in secs if x["name"] == "Unread"] == ["is:unread -is:chat"]
