"""Hide in the server's lists (docs/design-panes.md 4.5) and the F4 exception: a hidden task that waits on
Alex (or failed) still shows in Needs you, triage and the glance. Temp data only."""

import datetime as dt

import pytest

from magictodo import dispatch, ops, refs, triage, views
from magictodo.store import Store

TODAY = dt.date(2026, 11, 25)


@pytest.fixture
def store(tmp_path):
    return Store(tmp_path / "data")


def add(store, title, **kw):
    with store.transaction("test") as txn:
        return ops.add(txn, title, today=TODAY, **kw)


def hide(store, *tasks):
    for t in tasks:
        refs.set_state(store, f"task:{t['id']}", hidden=True)


def ids(rows):
    return {r["id"] for r in rows["tasks"]}


def test_select_drops_a_hidden_task_and_its_subtree_unless_all(store):
    a, b = add(store, "ZZ test keep", due="2026-11-20"), add(store, "ZZ test tuck", due="2026-11-20")
    c = add(store, "ZZ test tuck step", parent=b["id"], due="2026-11-20")
    hide(store, b)
    tasks = refs.read(store)
    assert views.select(tasks, TODAY) == {a["id"]}
    assert views.select(tasks, TODAY, due=True) == {a["id"]}
    assert views.select(tasks, TODAY, q="tuck") == set()
    assert views.select(tasks, TODAY, q="is:hidden") == {b["id"], c["id"]}
    assert views.select(tasks, TODAY, all=True) == set(tasks)
    assert views.alexs_due(tasks, TODAY) == {a["id"]}
    # Hide never changes the data: the plain read still has everything active
    assert views.select(store.read(), TODAY) == {a["id"], b["id"], c["id"]}


def test_list_rows_carry_hidden_and_summary_skips_it(store):
    a, b = add(store, "ZZ test keep", due="2026-11-20"), add(store, "ZZ test tuck", due="2026-11-20")
    hide(store, b)
    assert ids(views.list_rows(store, TODAY)) == {a["id"]}
    rows = views.list_rows(store, TODAY, all=True)["tasks"]
    assert {r["id"]: r.get("hidden") for r in rows} == {a["id"]: None, b["id"]: True}
    assert views.summary(store, TODAY)["due"] == 1
    assert views.task_detail(store, b["id"])["hidden"] is True


def waiting(store, title):
    """A task a Claude job handed back to Alex: assignee cleared, needs-alex tag, the question as its result."""
    with store.transaction("claude") as txn:
        t = ops.add(txn, title, assignee="claude", today=TODAY)
        ops.edit(txn, t["id"], assignee=None, tags=[dispatch.NEEDS_TAG], assignee_result="Which door?", today=TODAY)
    return t


def failed_job(store, title):
    t = add(store, title, assignee="claude")
    with store.transaction("claude") as txn:
        ops.edit(txn, t["id"], assignee=None, today=TODAY)   # gave up: no longer Claude's, the run failed
    with dispatch.state_lock(store) as box:
        box["state"]["runs"][f"{t['id']}@new"] = {"task": t["id"], "title": title, "status": "failed", "attempts": 3,
                                                  "starts": ["2026-11-25T10:00:00"], "error": "boom",
                                                  "finished": "2026-11-25T10:05:00"}
    return t


def test_f4_a_hidden_question_still_shows_in_needs_you_triage_and_glance(store):
    q = waiting(store, "ZZ test which door")
    other = add(store, "ZZ test hidden chore")
    hide(store, q, other)
    tasks = refs.read(store)
    rs = views.run_states(tasks, store.runs())
    assert views.select(tasks, TODAY, q="needs:me", runs=rs) == {q["id"]}                # Needs you
    assert views.select(tasks, TODAY, q="", runs=rs) == set()                           # but not an ordinary list
    assert views.select(tasks, TODAY, q="is:hidden", runs=rs) == {q["id"], other["id"]}
    assert [i["id"] for i in triage.backlog(store, TODAY)] == [q["id"]]                  # triage
    g = views.glance_payload(store, TODAY)
    assert [n["id"] for n in g["needs_you"]] == [q["id"]] and "needs you" in g["text"]   # glance + count
    rows = views.list_rows(store, TODAY, q="needs:me")["tasks"]
    assert [r["id"] for r in rows] == [q["id"]] and rows[0]["hidden"] is True            # GET /api/tasks?q=needs:me
    refs.set_state(store, f"task:{q['id']}", hidden=False)
    assert [i["id"] for i in triage.backlog(store, TODAY)] == [q["id"]]


def test_f4_a_hidden_failed_job_shows_but_a_hidden_finished_one_does_not(store):
    bad = failed_job(store, "ZZ test failed job")
    ok = add(store, "ZZ test finished job", assignee="claude")
    with dispatch.state_lock(store) as box:
        box["state"]["runs"][f"{ok['id']}@new"] = {"task": ok["id"], "title": "ZZ test finished job", "status": "done",
                                                   "attempts": 1, "starts": ["2026-11-25T10:00:00"],
                                                   "result": "Done.", "finished": "2026-11-25T10:05:00"}
    with store.transaction("test") as txn:
        ops.complete(txn, ok["id"], today=TODAY)
    assert {i["id"] for i in triage.backlog(store, TODAY)} == {ok["id"], bad["id"]}
    assert {r["id"] for r in views.glance(refs.read(store), store.runs(), TODAY)["finished_unread"]} == {ok["id"], bad["id"]}
    hide(store, bad, ok)
    tasks = refs.read(store)
    rs = views.run_states(tasks, store.runs())
    assert views.select(tasks, TODAY, q="is:failed", runs=rs) == {bad["id"]}   # the Claude tab's Failed
    assert views.select(tasks, TODAY, q="is:done", runs=rs) == set()
    assert [i["id"] for i in triage.backlog(store, TODAY)] == [bad["id"]]
    assert {r["id"] for r in views.glance(tasks, store.runs(), TODAY)["finished_unread"]} == {bad["id"]}
