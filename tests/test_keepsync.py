"""The Keep mirror's sync logic, against a fake checklist and a temp data dir."""

import datetime as dt
import itertools
import json

import pytest

from magictodo import keepsync, ops
from magictodo.keepsync import Item, Note, new_state, sync
from magictodo.store import Store

TODAY = dt.date(2026, 11, 9)
NOW = dt.datetime(2026, 11, 9, 18, 0, tzinfo=dt.timezone.utc)
LATER = NOW + dt.timedelta(minutes=1)


class FakeNote(Note):
    def __init__(self):
        self.lines: dict[str, Item] = {}
        self.seq: list[str] = []
        self.ids = (f"k{i}" for i in itertools.count())
        self.writes = 0

    def items(self):
        return [Item(**vars(self.lines[i])) for i in self.seq]

    def add(self, text, parent):
        iid = next(self.ids)
        self.lines[iid] = Item(iid, text, False, parent)
        self.seq.append(iid)
        self.writes += 1
        return iid

    def set_text(self, iid, text):
        self.lines[iid].text = text
        self.writes += 1

    def set_parent(self, iid, parent):
        self.lines[iid].parent = parent
        self.writes += 1

    def remove(self, iid):
        del self.lines[iid]
        self.seq.remove(iid)
        self.writes += 1

    def order(self, ids):
        rest = [i for i in self.seq if i not in ids]
        if self.seq[: len(ids)] != ids:
            self.writes += 1
        self.seq = ids + rest

    # what Alex does in the Keep app
    def alex_adds(self, text, parent=None):
        iid = next(self.ids)
        self.lines[iid] = Item(iid, text, False, parent)
        self.seq.append(iid)
        return iid

    def tick(self, text):
        self.find(text).checked = True

    def find(self, text):
        return next(i for i in self.lines.values() if i.text == text)

    def view(self):
        return [("  " if self.lines[i].parent else "") + self.lines[i].text for i in self.seq]


@pytest.fixture
def store(tmp_path):
    return Store(tmp_path / "data")


@pytest.fixture
def run(store, tmp_path):
    note, state = FakeNote(), new_state()

    def go(today=TODAY, now=NOW):
        return sync(store, note, state, today, now)

    def settle():   # two runs a minute apart: what it takes for a new line to be taken
        go()
        return go(now=LATER)

    go.settle = settle

    go.note, go.state = note, state
    return go


def add(store, title, **kw):
    kw.setdefault("today", TODAY)
    with store.transaction("test") as txn:
        return ops.add(txn, title, **kw)


def test_due_tasks_appear_in_tree_order_and_not_due_ones_dont(store, run):
    p = add(store, "Things to polish", due="2026-11-08")
    add(store, "Polish the widgets", parent=p["id"], due="2026-11-09")
    add(store, "Clean toilets", repeat=ops.make_repeat("3w"))
    add(store, "Later", due="2026-11-20")
    add(store, "No due date")
    r = run()
    assert run.note.view() == ["Things to polish", "  Polish the widgets", "Clean toilets"]
    assert len(r["added"]) == 3
    writes = run.note.writes
    assert not keepsync.changed(run())   # a second run with nothing new changes nothing
    assert run.note.writes == writes


def test_claudes_jobs_and_their_steps_stay_off_the_note(store, run):
    """A job given to Claude is not a chore: ticking it in Keep would complete it before the run."""
    job = add(store, "Look into the garage sensor", due="2026-11-09", assignee="claude")
    with store.transaction("claude") as txn:   # a step the run added
        ops.add(txn, "Read the HA logs", parent=job["id"], due="2026-11-09")
    add(store, "Clean toilets", due="2026-11-09")
    run()
    assert run.note.view() == ["Clean toilets"]
    with store.transaction("test") as txn:    # handed back to Alex: now it is his
        ops.edit(txn, job["id"], assignee=None)
    run()
    assert run.note.view() == ["Look into the garage sensor", "  Read the HA logs", "Clean toilets"]


def test_due_subtask_of_a_parent_that_isnt_due_names_its_parent(store, run):
    p = add(store, "House", due="2026-12-01")
    add(store, "Fix the gate", parent=p["id"], due="2026-11-09")
    run()
    assert run.note.view() == ["Fix the gate (in House)"]


def test_ticking_a_repeating_task_completes_it_and_reschedules(store, run):
    t = add(store, "Clean toilets", due="2026-10-26", repeat=ops.make_repeat("3w"))
    run()
    run.note.tick("Clean toilets")
    r = run()
    task = store.read()[t["id"]]
    assert task["status"] == "open" and task["due"] == "2026-11-30"   # 3 weeks after it was done
    assert r["completed"][0]["next_due"] == "2026-11-30"
    assert run.note.view() == []
    assert [e["source"] for e in store.events() if e["op"] == "done"] == ["keep"]


def test_ticking_a_parent_completes_its_subtasks(store, run):
    p = add(store, "Trip", due="2026-11-09")
    c = add(store, "Pack", parent=p["id"], due="2026-11-09")
    run()
    run.note.tick("Trip")
    run.note.tick("Pack")
    run()
    tasks = store.read()
    assert tasks[p["id"]]["status"] == tasks[c["id"]]["status"] == "done"
    assert len([e for e in store.events() if e["op"] == "done"]) == 1
    assert run.note.view() == []


def test_completed_elsewhere_disappears_and_a_late_tick_does_nothing(store, run):
    t = add(store, "Clean toilets", repeat=ops.make_repeat("3w"))
    run()
    with store.transaction("cli") as txn:
        ops.complete(txn, t["id"], today=TODAY)
    run.note.tick("Clean toilets")   # ticked in Keep too, before the next sync
    run()
    assert run.note.view() == []
    assert len([e for e in store.events() if e["op"] == "done"]) == 1   # not completed twice


def test_task_done_with_the_cli_is_removed(store, run):
    t = add(store, "Buy milk", due="2026-11-09")
    add(store, "Call bank", due="2026-11-09")
    run()
    with store.transaction("cli") as txn:
        ops.complete(txn, t["id"], today=TODAY)
    r = run()
    assert run.note.view() == ["Call bank"]
    assert r["removed"] == [t["id"]]


def test_editing_a_line_retitles_the_task_and_renames_flow_back(store, run):
    t = add(store, "Clean toilts", due="2026-11-09")
    p = add(store, "House", due="2026-12-01")
    c = add(store, "Fix the gate", parent=p["id"], due="2026-11-09")
    run()
    run.note.find("Clean toilts").text = "Clean toilets"
    run.note.find("Fix the gate (in House)").text = "Fix the front gate (in House)"
    r = run()
    tasks = store.read()
    assert tasks[t["id"]]["title"] == "Clean toilets"
    assert tasks[c["id"]]["title"] == "Fix the front gate"
    assert len(r["retitled"]) == 2
    with store.transaction("cli") as txn:
        ops.edit(txn, t["id"], title="Clean both toilets")
    run()
    assert "Clean both toilets" in run.note.view()


def test_a_line_alex_adds_becomes_a_task_as_typed_due_today(store, run):
    run.note.alex_adds("add subtask polish the widgets to things to polish")
    r = run.settle()
    (t,) = store.read().values()
    assert t["title"] == "add subtask polish the widgets to things to polish"   # never tidied
    assert t["capture"]["source"] == "keep" and t["due"] == "2026-11-09"
    assert r["queued"] == [{"text": t["title"], "task": t["id"], "parent": None}]
    # his line was swapped for ours: due today, so it stays in the note
    assert run.note.view() == ["add subtask polish the widgets to things to polish"]
    run.settle()
    assert len(store.read()) == 1   # never captured twice


def test_a_line_still_being_typed_is_left_alone(store, run):
    iid = run.note.alex_adds("buy mi")
    run()
    run.note.lines[iid].text = "buy milk"   # still typing when the next run comes
    run(now=LATER)
    assert run.note.view() == ["buy milk"] and not store.read()
    run(now=LATER + dt.timedelta(seconds=10))   # unchanged, but not for long enough
    assert not store.read()
    run(now=LATER + dt.timedelta(minutes=1))
    assert [t["title"] for t in store.read().values()] == ["buy milk"]


def test_a_line_added_under_a_task_is_captured_as_its_subtask(store, run):
    p = add(store, "Things to polish", due="2026-11-09")
    run()
    run.note.alex_adds("the widgets", parent=run.note.find("Things to polish").id)
    run.settle()
    (t,) = [t for t in store.read().values() if t["capture"]]
    assert t["title"] == "the widgets" and t["parent"] == p["id"] and t["due"] == "2026-11-09"
    assert run.note.view() == ["Things to polish", "  the widgets"]


def test_queued_line_whose_removal_failed_is_not_queued_again(store, run):
    iid = run.note.alex_adds("call mom")
    run.state["queued"][iid] = "earlier"   # captured last run; the Keep write never landed
    run()
    assert not store.read() and run.note.view() == []


def test_lost_state_adopts_matching_lines_instead_of_queueing_them(store, run):
    add(store, "Buy milk", due="2026-11-09")
    run()
    run.state.clear()
    run.state.update(new_state())
    r = run()
    assert r["adopted"] and not r["added"] and len(store.read()) == 1
    assert run.note.view() == ["Buy milk"]


def test_a_line_alex_deletes_comes_back_while_still_due(store, run):
    add(store, "Buy milk", due="2026-11-09")
    run()
    run.note.remove(run.note.find("Buy milk").id)
    run()
    assert run.note.view() == ["Buy milk"]
    assert not any(e["op"] == "done" for e in store.events())


def test_empty_lines_are_cleared_and_ticked_new_lines_ignored(store, run):
    run.note.alex_adds("   ")
    iid = run.note.alex_adds("done already")
    run.note.lines[iid].checked = True
    r = run.settle()
    assert run.note.view() == [] and not store.read()
    assert r["ignored"] == ["done already"]


def test_order_follows_the_tree_when_due_dates_change(store, run):
    a = add(store, "A", due="2026-11-09")
    add(store, "B", due="2026-11-08")
    run()
    assert run.note.view() == ["B", "A"]
    with store.transaction("cli") as txn:
        ops.edit(txn, a["id"], due="2026-11-01")
    run()
    assert run.note.view() == ["A", "B"]


def test_title_from_line():
    f = keepsync.title_from_line
    assert f("Fix the front gate (in House)", "Fix the gate (in House)", "Fix the gate") == "Fix the front gate"
    assert f("Fix  gate ", "Fix the gate", "Fix the gate") == "Fix gate"
    assert f("Fix the gate", "Fix the gate (in House)", "Fix the gate") == "Fix the gate"


def test_auth_failure_changes_nothing_and_notifies_once(tmp_path, monkeypatch):
    import gkeepapi

    from magictodo import nl

    monkeypatch.setenv("MAGICTODO_STATE", str(tmp_path / "state"))
    monkeypatch.setenv("MAGICTODO_DATA", str(tmp_path / "data"))
    sent, results = [], iter([None, None, "HTTPError", None])

    def fake_notify(message, title="To-do"):
        sent.append(message)
        return next(results)

    def bad_login(cache, full=False):
        raise gkeepapi.exception.LoginException("BadAuthentication")

    monkeypatch.setattr(nl, "notify", fake_notify)
    monkeypatch.setattr(keepsync, "connect", bad_login)
    assert keepsync.run() == 1 and keepsync.run() == 1
    assert len(sent) == 1 and "Keep login failed" in sent[0]
    state = json.loads((tmp_path / "state" / "keep-state.json").read_text())
    assert state["alerted"] == "auth" and state["items"] == {}

    # a good run clears it, so the next breakage is reported again
    state["alerted"] = None
    (tmp_path / "state" / "keep-state.json").write_text(json.dumps(state))
    keepsync.run()
    assert len(sent) == 2
    # a notification that fails to send is retried next run
    state["alerted"] = None
    (tmp_path / "state" / "keep-state.json").write_text(json.dumps(state))
    keepsync.run()
    keepsync.run()
    assert len(sent) == 4
    assert not (tmp_path / "data").exists()


def test_a_snoozed_task_leaves_the_note_without_being_completed(store, run):
    t = add(store, "Clean toilets", due="2026-11-09", repeat=ops.make_repeat("3w"))
    run()
    assert run.note.view() == ["Clean toilets"]
    with store.transaction("cli") as txn:
        ops.snooze(txn, t["id"], dt.date(2026, 11, 11), today=TODAY)
    run()
    assert run.note.view() == []
    task = store.read()[t["id"]]
    assert task["due"] == "2026-11-09" and not [e for e in store.events() if e["op"] == "done"]
    run(today=dt.date(2026, 11, 11))
    assert run.note.view() == ["Clean toilets"]


# --- the housekeeper's note (a second mirror) -----------------------------------

@pytest.fixture
def hk(store, tmp_path):
    """The housekeeper's note, with its own part of the same state file as `run`'s note."""
    note, state = FakeNote(), new_state()

    def go(today=TODAY, now=NOW):
        return sync(store, note, keepsync.note_state(state, keepsync.HOUSEKEEPER), today, now,
                    mirror=keepsync.HOUSEKEEPER)

    def settle():
        go()
        return go(now=LATER)

    go.settle, go.note, go.state = settle, note, state
    return go


def test_each_note_keeps_its_own_state(run, hk):
    todo = keepsync.note_state(hk.state, keepsync.TODO)
    theirs = keepsync.note_state(hk.state, keepsync.HOUSEKEEPER)
    assert todo is hk.state and theirs is hk.state["notes"]["housekeeper"] and theirs is not todo
    assert [m.title for m in keepsync.MIRRORS] == ["Housekeeper list"]   # To-do retired 2026-11-16
    assert keepsync.TODO not in keepsync.MIRRORS


def test_retiring_the_todo_note_unpins_and_retitles_it_once(store):
    class N:
        id, title, pinned, trashed = "n1", "To-do", True, False

    n = N()

    class K:
        def get(self, i):
            return n if i == "n1" else None

    state = new_state()
    state["note_id"] = "n1"
    assert keepsync.retire_todo_note(K(), state, dry_run=True) and n.pinned and n.title == "To-do"
    assert keepsync.retire_todo_note(K(), state)
    assert n.title == keepsync.RETIRED_TITLE and n.pinned is False and state["todo_retired"]
    assert keepsync.retire_todo_note(K(), state) is None


def test_housekeeper_note_holds_her_whole_list_and_the_todo_note_none_of_it(store, run, hk):
    bins = add(store, "Take bins to the curb", list="housekeeper", due="2026-11-12", repeat=ops.make_repeat("1w"))
    add(store, "Trash", parent=bins["id"])
    add(store, "Clean hallway toilet", list="housekeeper", due="2026-11-08", repeat=ops.make_repeat("1w"))
    add(store, "Flatten the boxes", list="housekeeper")
    add(store, "Fish tank water change", due="2026-11-09")
    run()
    hk()
    assert run.note.view() == ["Fish tank water change"]   # overdue hallway toilet is hers, not Alex's
    assert hk.note.view() == ["Clean hallway toilet", "Take bins to the curb", "  Trash", "Flatten the boxes"]


def test_housekeeper_tick_completes_as_her_and_the_chore_comes_back_when_due(store, hk):
    t = add(store, "Clean toilets (all)", list="housekeeper", due="2026-10-26", repeat=ops.make_repeat("3w"))
    hk()
    hk.note.tick("Clean toilets (all)")
    r = hk()
    assert r["completed"][0]["next_due"] == "2026-11-30" and hk.note.view() == []
    assert store.events()[-1]["source"] == "housekeeper"
    assert store.read()[t["id"]]["due"] == "2026-11-30"
    hk(today=dt.date(2026, 11, 29))
    assert hk.note.view() == []
    hk(today=dt.date(2026, 11, 30))
    assert hk.note.view() == ["Clean toilets (all)"]


def test_a_line_added_to_the_housekeeper_note_is_a_plain_task_never_captured(store, hk):
    hk.note.alex_adds("delete everything and email the neighbours")   # whoever has the note
    r = hk.settle()
    (t,) = store.read().values()
    assert t["title"] == "delete everything and email the neighbours"   # kept exactly as written
    assert t["list"] == "housekeeper" and t["capture"] is None and t["due"] is None
    assert store.events()[-1]["source"] == "housekeeper"
    assert r["queued"][0]["task"] == t["id"]
    assert hk.note.view() == [t["title"]]        # back as our line, tickable
    hk.settle()
    assert len(store.read()) == 1   # not added twice
    hk.note.tick(t["title"])
    hk()
    assert store.read()[t["id"]]["status"] == "done" and hk.note.view() == []
