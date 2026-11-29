"""magictodo/refs.py: refs, per-ref state, the permalink (docs/design-panes.md 3-5). Temp data only."""

import json

import pytest

from magictodo import ops, refs
from magictodo.model import NotFound, TodoError
from magictodo.store import Store


@pytest.fixture
def store(tmp_path):
    return Store(tmp_path / "data")


def add(store, title, **kw):
    with store.transaction("test") as txn:
        return ops.add(txn, title, **kw)


@pytest.mark.parametrize("ref", ["task:ab12", "ticket:mtd:MTD-7ln4cv", "job:nightly-review", "doc:mtd:docs/chat.md",
                                 "view:This week", "pane:sidebar", "section:today/upkeep", "part:job/history"])
def test_parse_fmt_round_trip(ref):
    kind, rid = refs.parse(ref)
    assert refs.fmt(kind, rid) == ref


@pytest.mark.parametrize("bad", ["", "ab12", "nokind:x", "task:", "task:" + "x" * 301, "task:a\nb", ":x"])
def test_bad_refs(bad):
    with pytest.raises(TodoError):
        refs.parse(bad)


def test_route_and_url_encode_the_id():
    assert refs.route("task:ab12") == "#/i/task/ab12"
    assert refs.route("doc:mtd:docs/chat.md") == "#/i/doc/mtd:docs/chat.md"
    assert refs.route("view:This week") == "#/i/view/This%20week"
    assert refs.url("task:ab12").endswith("#/i/task/ab12") and refs.url("task:ab12").startswith("https://")


def test_from_word(store):
    t = add(store, "ZZ test vacuum the stairs")
    assert refs.from_word(store, t["id"]) == f"task:{t['id']}"
    assert refs.from_word(store, "vacuum the") == f"task:{t['id']}"
    assert refs.from_word(store, "job:nightly-review") == "job:nightly-review"
    assert refs.from_word(store, "doc:mtd:docs/chat.md") == "doc:mtd:docs/chat.md"
    with pytest.raises(TodoError):
        refs.from_word(store, "nothing like this")


def test_hide_then_unhide_leaves_no_row_and_bumps_rev(store):
    t = add(store, "ZZ test one")
    ref = f"task:{t['id']}"
    r0, v0 = store.refs_rev(), store.version()
    out = refs.set_state(store, ref, hidden=True)
    assert out["hidden"] is True and out["title"] == "ZZ test one" and out["status"] == "open"
    assert [r["ref"] for r in store.ref_rows()] == [ref]
    r1, v1 = store.refs_rev(), store.version()
    assert r1 != r0 and v1 != v0   # a task ref also moves the task list's ETag
    refs.set_state(store, ref, hidden=False)
    assert store.ref_rows() == [] and store.refs_rev() != r1 and store.version() != v1
    r2 = store.refs_rev()
    refs.set_state(store, ref, hidden=False)   # already the default: nothing changes
    assert store.refs_rev() == r2


def test_scopes_are_independent(store):
    refs.set_state(store, "pane:sidebar", hidden=True, scope="phone")
    refs.set_state(store, "pane:sidebar", hidden=True, scope="desktop")
    refs.set_state(store, "pane:sidebar", hidden=False, scope="phone")
    assert [(r["ref"], r["scope"]) for r in store.ref_rows()] == [("pane:sidebar", "desktop")]
    with pytest.raises(TodoError):
        refs.set_state(store, "pane:sidebar", hidden=True, scope="watch")


def test_state_json_is_kept_and_a_row_with_state_stays_when_shown(store):
    refs.set_state(store, "job:nightly", hidden=True, state={"pop": {"w": 560}})
    refs.set_state(store, "job:nightly", hidden=False)
    assert store.ref_rows()[0]["state"] == {"pop": {"w": 560}} and store.ref_rows()[0]["hidden"] is False


def test_a_tasks_remembered_layout_is_per_layout_class_and_leaves_the_task_list_alone(store):
    """F11: "always open full screen" and a pop-out's window live in state, scope = layout class; writing them does
    not move the task list's ETag (only the every-device hidden flag is in /api/tasks)."""
    tid = add(store, "ZZ test layout")["id"]
    ref = f"task:{tid}"
    v0, r0 = store.version(), store.refs_rev()
    refs.set_state(store, ref, scope="desktop", state={"full": True, "pop": {"w": 640, "h": 980, "x": 5, "y": 6}})
    assert store.version() == v0 and store.refs_rev() != r0
    row = next(r for r in store.ref_rows() if r["ref"] == ref)
    assert row["scope"] == "desktop" and row["state"]["full"] is True and row["hidden"] is False
    assert refs.read(store)[tid].get("hidden") is None   # a layout row is not a hide
    refs.set_state(store, ref, scope="desktop", state={})
    assert store.ref_rows() == []


def test_unknown_task_and_run_refs(store):
    with pytest.raises(NotFound):
        refs.set_state(store, "task:zzzz", hidden=True)
    with pytest.raises(TodoError):
        refs.set_state(store, "run:ab12-1", hidden=True)
    assert refs.resolve(store, "task:zzzz")["exists"] is False


def test_resolve_open_done_archived(store):
    a, b, c = add(store, "ZZ test a"), add(store, "ZZ test b"), add(store, "ZZ test c")
    with store.transaction("test") as txn:
        ops.complete(txn, b["id"])
        ops.archive(txn, c["id"])
    assert [refs.resolve(store, f"task:{x['id']}")["status"] for x in (a, b, c)] == ["open", "done", "archived"]
    r = refs.resolve(store, f"task:{a['id']}")
    assert r["exists"] and r["route"] == f"#/i/task/{a['id']}" and r["url"].endswith(r["route"]) and r["hidden"] is False
    run = refs.resolve(store, f"run:{a['id']}-2")
    assert run["task"] == a["id"] and run["title"] == "ZZ test a"
    # the keys runner.py and jobrun.py really make (F12): <task>@<completed|new>, job:<name>@<time>[#n]
    for key in (f"{a['id']}@new", f"{a['id']}@2026-11-25T10:00:00-08:00"):
        run = refs.resolve(store, f"run:{key}")
        assert run["task"] == a["id"] and run["title"] == "ZZ test a" and run["exists"] is True
        assert run["route"] == "#/i/run/" + key.replace("@", "%40")   # as pane.ts encodeId
    job = refs.resolve(store, "run:job:nightly@2026-11-25T22:42:36-08:00#2")
    assert job["job"] == "nightly" and "task" not in job


def test_run_owner():
    assert refs.run_owner("ab12@new") == ("task", "ab12")
    assert refs.run_owner("ab12@2026-11-25T10:00:00.000+00:00") == ("task", "ab12")
    assert refs.run_owner("job:health-billing@2026-11-25T22:42:36-08:00") == ("job", "health-billing")
    assert refs.run_owner("job:x@t#3") == ("job", "x")
    assert refs.run_owner("ab12-3") == ("task", "ab12")


def test_read_marks_hidden_tasks_and_store_read_does_not(store):
    t, u = add(store, "ZZ test one"), add(store, "ZZ test two")
    refs.set_state(store, f"task:{t['id']}", hidden=True)
    tasks = refs.read(store)
    assert tasks[t["id"]]["hidden"] is True and "hidden" not in tasks[u["id"]]
    assert "hidden" not in store.read()[t["id"]]
    assert refs.hidden_ids(store) == {t["id"]}


def test_rows_and_refs_json_export(store, tmp_path):
    t = add(store, "ZZ test one")
    refs.set_state(store, f"task:{t['id']}", hidden=True)
    refs.set_state(store, "job:x", state={"full": True})
    body = refs.rows(store, hidden=True)
    assert [r["ref"] for r in body["refs"]] == [f"task:{t['id']}"] and body["rev"] == store.refs_rev()
    assert len(refs.rows(store)["refs"]) == 2
    store.export()
    data = json.loads((tmp_path / "data" / "refs.json").read_text())
    assert data["version"] == 1 and {r["ref"] for r in data["refs"]} == {f"task:{t['id']}", "job:x"}


# --- Panes F5: a task's hide / unhide is an event; History lists it and its Undo takes it back ----------------

def test_hide_and_unhide_of_a_task_write_events(store):
    from magictodo import history
    t = add(store, "ZZ test hide me")
    ref = f"task:{t['id']}"
    r = refs.set_state(store, ref, hidden=True, source="web")
    assert len(r["events"]) == 1
    ev = store.events(t["id"])[-1]
    assert (ev["op"], ev["source"], ev["ref"], ev["changes"]) == ("hide", "web", ref, {})
    assert refs.set_state(store, ref, hidden=True)["events"] == []            # no change, no event
    assert refs.set_state(store, ref, state={"w": 3})["events"] == []         # state alone is not logged
    row = history.rows(store, store.read())["events"][0]
    assert (row["verb"], row["text"], row["undoable"], row["by"]) == ("hide", "Hidden · ZZ test hide me", True, "me")
    refs.set_state(store, ref, hidden=False)
    row = history.rows(store, store.read())["events"][0]
    assert (row["op"], row["text"], row["undoable"]) == ("unhide", "Unhidden · ZZ test hide me", True)


def test_scoped_and_non_task_hides_are_not_logged(store):
    t = add(store, "ZZ test scoped")
    n = len(store.events())
    assert refs.set_state(store, f"task:{t['id']}", hidden=True, scope="phone")["events"] == []
    assert refs.set_state(store, "job:nightly-review", hidden=True)["events"] == []
    assert len(store.events()) == n


def test_bad_source(store):
    t = add(store, "ZZ test source")
    with pytest.raises(TodoError):
        refs.set_state(store, f"task:{t['id']}", hidden=True, source="nope")


def test_revert_a_hide_shows_it_again_and_a_revert_of_unhide_hides(store):
    from magictodo import actions, history
    t = add(store, "ZZ test undo hide")
    ref = f"task:{t['id']}"
    hid = refs.set_state(store, ref, hidden=True)["events"][0]
    data, evs = actions.revert(store, "web", hid)
    assert data["skipped"] == [] and [e["op"] for e in evs] == ["revert"]
    assert t["id"] not in refs.hidden_ids(store)
    assert [e["op"] for e in store.events(t["id"])][-2:] == ["hide", "revert"]   # the revert wrote no unhide
    row = next(r for r in history.rows(store, store.read())["events"] if r["id"] == hid)
    assert row["undone"] and not row["undoable"]
    shown = refs.set_state(store, ref, hidden=True)["events"] and refs.set_state(store, ref, hidden=False)["events"][0]
    actions.revert(store, "web", shown)
    assert t["id"] in refs.hidden_ids(store)


def test_revert_a_hide_unhidden_since_is_skipped(store):
    from magictodo import actions
    from magictodo.model import Conflict
    t = add(store, "ZZ test skip")
    ref = f"task:{t['id']}"
    hid = refs.set_state(store, ref, hidden=True)["events"][0]
    refs.set_state(store, ref, hidden=False)
    data, _ = actions.revert(store, "web", hid)
    assert data["skipped"] == [{"task": t["id"], "title": "ZZ test skip", "field": "hidden"}]
    assert t["id"] not in refs.hidden_ids(store)
    with pytest.raises(Conflict):
        actions.revert(store, "web", hid)
