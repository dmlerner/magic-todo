"""Core tests: recurrence, store, ops and the CLI. Always against a temp data dir."""

import datetime as dt
import json
import multiprocessing
import subprocess
from pathlib import Path

import pytest

from magictodo import cli, ops
from magictodo.dates import DateError, add_interval, parse_due, parse_interval
from magictodo.model import TodoError, resolve
from magictodo.recur import next_due
from magictodo.store import Store

D = dt.date.fromisoformat
ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture(autouse=True)
def data_dir(tmp_path, monkeypatch):
    d = tmp_path / "data"
    monkeypatch.setenv("MAGICTODO_DATA", str(d))
    monkeypatch.delenv("MAGICTODO_TODAY", raising=False)
    monkeypatch.delenv("MAGICTODO_SOURCE", raising=False)
    return d


@pytest.fixture
def store(data_dir):
    return Store(data_dir)


def todo(capsys, *argv, today=None, monkeypatch=None):
    """Run the CLI with --json; return (exit code, parsed output)."""
    if today:
        monkeypatch.setenv("MAGICTODO_TODAY", today)
    code = cli.main(["--json", *argv])
    out = capsys.readouterr().out
    return code, (json.loads(out) if out.strip() else None)


# --- the reason this project exists ------------------------------------------

def test_toilets_completed_late_restart_the_clock(store):
    with store.transaction("test") as txn:
        t = ops.add(txn, "clean toilets", due="2026-11-01", repeat=ops.make_repeat("3w"))
    with store.transaction("test") as txn:
        t = ops.complete(txn, t["id"], at=D("2026-11-15"), today=D("2026-11-15"))
    assert t["due"] == "2026-12-06"  # not 2026-11-22
    assert t["status"] == "open"
    assert t["hide_until"] == "2026-12-06"
    assert ops.completions(store.events(), t["id"])[0]["completed_on"] == "2026-11-15"


def test_toilets_through_the_cli(capsys, monkeypatch):
    code, t = todo(capsys, "add", "clean toilets", "--every", "3w", "--due", "2026-11-01")
    assert code == 0
    code, t = todo(capsys, "done", "toilets", today="2026-11-15", monkeypatch=monkeypatch)
    assert (t["due"], t["status"]) == ("2026-12-06", "open")
    # Hidden until then: out of the default and due lists, in --all.
    assert todo(capsys, "list")[1]["tasks"] == []
    assert todo(capsys, "list", "--due")[1]["tasks"] == []
    assert [x["title"] for x in todo(capsys, "list", "--all")[1]["tasks"]] == ["clean toilets"]
    monkeypatch.setenv("MAGICTODO_TODAY", "2026-12-06")
    assert [x["title"] for x in todo(capsys, "list", "--due")[1]["tasks"]] == ["clean toilets"]


def test_repeat_from_due_skips_forward_past_today():
    rep = {"every": "1w", "from": "due"}
    assert next_due(rep, "2026-11-01", D("2026-11-03"), D("2026-11-03")) == "2026-11-08"
    # Logged very late: step past today, don't land in the past.
    assert next_due(rep, "2026-11-01", D("2026-11-20"), D("2026-11-20")) == "2026-11-22"
    # On time with from=completion is the same as from=due.
    assert next_due({"every": "3w"}, "2026-11-01", D("2026-11-01"), D("2026-11-01")) == "2026-11-22"


def test_repeat_keeps_time_of_day_and_month_ends():
    assert next_due({"every": "1d"}, "2026-11-01T08:30", D("2026-11-05"), D("2026-11-05")) == "2026-11-06T08:30"
    assert next_due({"every": "1m", "from": "due"}, "2026-01-31", D("2026-01-31"), D("2026-01-31")) == "2026-02-28"
    # Stepping from the base keeps the 31st, rather than drifting to the 28th.
    assert next_due({"every": "1m", "from": "due"}, "2026-01-31", D("2026-03-05"), D("2026-03-05")) == "2026-03-31"


def test_repeat_without_due_starts_due_today(store):
    with store.transaction("test") as txn:
        t = ops.add(txn, "water plants", repeat=ops.make_repeat("1w"), today=D("2026-11-09"))
    assert t["due"] == "2026-11-09"


def test_changing_interval_reschedules_from_last_completion(store):
    """Toilets every 3w, done 11-09 (due 11-30); made every 2w -> due 11-23, not 11-30."""
    with store.transaction("test") as txn:
        t = ops.add(txn, "clean toilets", due="2026-11-01T09:00", repeat=ops.make_repeat("3w"))
        t = ops.complete(txn, t["id"], at=D("2026-11-09"), today=D("2026-11-09"))
    assert t["due"] == "2026-11-30T09:00"
    with store.transaction("test") as txn:
        t = ops.edit(txn, t["id"], repeat=ops.make_repeat("2w"), today=D("2026-11-10"))
    assert (t["due"], t["hide_until"]) == ("2026-11-23T09:00", "2026-11-23")
    # A new interval that already ran out is due now and shown today, not hidden in the past.
    with store.transaction("test") as txn:
        t = ops.edit(txn, t["id"], repeat=ops.make_repeat("1d"), today=D("2026-11-20"))
    assert (t["due"], t["hide_until"]) == ("2026-11-10T09:00", "2026-11-20")


def test_changing_interval_leaves_due_alone_when_not_applicable(store):
    with store.transaction("test") as txn:
        never = ops.add(txn, "never done", due="2026-11-15", repeat=ops.make_repeat("3w"))
        both = ops.add(txn, "due given too", due="2026-11-01", repeat=ops.make_repeat("3w"))
        fromdue = ops.add(txn, "from due", due="2026-11-01", repeat=ops.make_repeat("3w", from_due=True))
        for x in (both, fromdue):
            ops.complete(txn, x["id"], at=D("2026-11-09"), today=D("2026-11-09"))
    with store.transaction("test") as txn:
        never = ops.edit(txn, never["id"], repeat=ops.make_repeat("2w"), today=D("2026-11-10"))
        both = ops.edit(txn, both["id"], repeat=ops.make_repeat("2w"), due="2026-12-25", today=D("2026-11-10"))
        fromdue = ops.edit(txn, fromdue["id"], repeat=ops.make_repeat("2w", from_due=True), today=D("2026-11-10"))
        same = ops.edit(txn, both["id"], repeat=ops.make_repeat("2w"), today=D("2026-11-10"))
    assert never["due"] == "2026-11-15"
    assert both["due"] == same["due"] == "2026-12-25"
    assert fromdue["due"] == "2026-11-22"


def test_making_an_undated_task_repeat_makes_it_due_today(store):
    """Like add(): a task made to repeat with an edit must not sit undated forever."""
    with store.transaction("test") as txn:
        t = ops.add(txn, "clean the gutters")
        dated = ops.add(txn, "dated", due="2026-11-20")
    with store.transaction("test") as txn:
        t = ops.edit(txn, t["id"], repeat=ops.make_repeat("3w"), today=D("2026-11-09"))
        dated = ops.edit(txn, dated["id"], repeat=ops.make_repeat("3w"), today=D("2026-11-09"))
        given = ops.add(txn, "given", )
        given = ops.edit(txn, given["id"], repeat=ops.make_repeat("1w"), due="2026-12-01", today=D("2026-11-09"))
        stop = ops.add(txn, "stop")
        stop = ops.edit(txn, stop["id"], repeat=None, today=D("2026-11-09"))
    assert t["due"] == "2026-11-09" and dated["due"] == "2026-11-20"
    assert given["due"] == "2026-12-01" and stop["due"] is None


def test_changing_interval_through_the_cli(capsys, monkeypatch):
    todo(capsys, "add", "clean toilets", "--every", "3w", "--due", "2026-11-01")
    todo(capsys, "done", "toilets", today="2026-11-09", monkeypatch=monkeypatch)
    _, t = todo(capsys, "edit", "toilets", "--every", "2w", today="2026-11-10", monkeypatch=monkeypatch)
    assert (t["due"], t["hide_until"]) == ("2026-11-23", "2026-11-23")


# --- subtasks ------------------------------------------------------------------

def _tree(store):
    with store.transaction("test") as txn:
        p = ops.add(txn, "weekly review", repeat=ops.make_repeat("1w"), due="2026-11-09")
        a = ops.add(txn, "inbox zero", parent=p["id"])
        b = ops.add(txn, "plan week", parent=p["id"])
        c = ops.add(txn, "check calendar", parent=b["id"])
    return p, a, b, c


def test_completing_repeating_parent_reopens_subtasks(store):
    p, a, b, c = _tree(store)
    with store.transaction("test") as txn:
        ops.complete(txn, a["id"], today=D("2026-11-09"))
        ops.complete(txn, c["id"], today=D("2026-11-09"))
    assert store.read()[c["id"]]["status"] == "done"
    with store.transaction("test") as txn:
        ops.complete(txn, p["id"], today=D("2026-11-09"))
    tasks = store.read()
    assert [tasks[x["id"]]["status"] for x in (p, a, b, c)] == ["open"] * 4
    assert tasks[p["id"]]["due"] == "2026-11-16"


def test_completing_plain_parent_completes_subtasks_and_undo_restores(store):
    with store.transaction("test") as txn:
        p = ops.add(txn, "things to polish")
        a = ops.add(txn, "polish the widgets", parent=p["id"])
        b = ops.add(txn, "already done one", parent=p["id"])
        ops.complete(txn, b["id"])
    with store.transaction("test") as txn:
        ops.complete(txn, p["id"])
    assert {t["status"] for t in store.read().values()} == {"done"}
    with store.transaction("test") as txn:
        ops.undo(txn, p["id"], store.events())
    tasks = store.read()
    assert tasks[p["id"]]["status"] == tasks[a["id"]]["status"] == "open"
    assert tasks[b["id"]]["status"] == "done"  # was done before; undo doesn't reopen it


def test_undo_repeating_completion_restores_due(store):
    with store.transaction("test") as txn:
        t = ops.add(txn, "clean toilets", due="2026-11-01", repeat=ops.make_repeat("3w"))
    with store.transaction("test") as txn:
        ops.complete(txn, t["id"], at=D("2026-11-15"), today=D("2026-11-15"))
    with store.transaction("test") as txn:
        t = ops.undo(txn, t["id"], store.events())
    assert (t["due"], t["hide_until"], t["completed"]) == ("2026-11-01", None, None)
    assert ops.completions(store.events(), t["id"]) == []
    with store.transaction("test") as txn, pytest.raises(TodoError, match="no completion"):
        ops.undo(txn, t["id"], store.events())


def test_hidden_parent_hides_subtasks_in_lists(capsys, monkeypatch):
    todo(capsys, "add", "weekly review", "--every", "1w", "--due", "2026-11-09")
    todo(capsys, "add", "inbox zero", "--parent", "weekly")
    todo(capsys, "done", "weekly review", today="2026-11-09", monkeypatch=monkeypatch)
    assert todo(capsys, "list")[1]["tasks"] == []


def test_due_subtask_of_undue_parent_shows_with_context(capsys, monkeypatch):
    todo(capsys, "add", "garage")
    todo(capsys, "add", "buy shelves", "--parent", "garage", "--due", "2026-11-09")
    rows = todo(capsys, "list", "--due", today="2026-11-09", monkeypatch=monkeypatch)[1]["tasks"]
    assert [r["title"] for r in rows] == ["buy shelves"]
    cli.main(["list", "--due"])
    assert "(in garage)" in capsys.readouterr().out


def test_move_and_cycles(store):
    with store.transaction("test") as txn:
        a = ops.add(txn, "a")
        b = ops.add(txn, "b", parent=a["id"])
        with pytest.raises(TodoError, match="under itself"):
            ops.move(txn, a["id"], b["id"])
        ops.move(txn, b["id"], None)
    assert store.read()[b["id"]]["parent"] is None


def _titles(store, parent=None, list_=None):
    from magictodo.model import sibling_group
    return [t["title"] for t in sibling_group(store.read(), parent, list_)]


def test_hand_order_of_subtasks(store):
    """Drag and drop: place() puts a task next to a sibling; the group becomes hand-ordered and
    later moves only touch the moved task."""
    with store.transaction("test") as txn:
        p = ops.add(txn, "polish")
        ids = {n: ops.add(txn, n, parent=p["id"], due=d)["id"] for n, d in
               [("a", "2026-11-03"), ("b", "2026-11-01"), ("c", None)]}
    assert _titles(store, p["id"]) == ["b", "a", "c"]          # no hand order yet: by due
    with store.transaction("test") as txn:
        ops.place(txn, ids["c"], before=ids["b"])
    assert _titles(store, p["id"]) == ["c", "b", "a"]
    assert [store.read()[ids[n]]["position"] for n in "cba"] == [1, 2, 3]   # numbered once
    with store.transaction("test") as txn:
        ops.place(txn, ids["a"], after=ids["c"])
    assert _titles(store, p["id"]) == ["c", "a", "b"]
    ev = store.events()[-1]
    assert ev["op"] == "move" and list(ev["changes"]) == [ids["a"]]          # only the moved task
    assert store.read()[ids["a"]]["position"] == 1.5
    with store.transaction("test") as txn:
        d = ops.add(txn, "d", parent=p["id"], due="2026-10-01")
    assert _titles(store, p["id"]) == ["c", "a", "b", "d"]                   # new: at the end
    with store.transaction("test") as txn:
        ops.place(txn, d["id"], before=ids["c"])
        ops.place(txn, ids["b"], parent=p["id"])                              # to the end
    assert _titles(store, p["id"]) == ["d", "c", "a", "b"]
    with store.transaction("test") as txn:
        ops.unorder(txn, parent=p["id"])
    assert _titles(store, p["id"]) == ["d", "b", "a", "c"]                   # by due again
    assert all(t["position"] is None for t in store.read().values())


def test_place_reparents_and_moves_between_lists(store):
    with store.transaction("test") as txn:
        h1 = ops.add(txn, "h1", list="house")
        h2 = ops.add(txn, "h2", list="house")
        x = ops.add(txn, "x")
        sub = ops.add(txn, "sub", parent=h1["id"])
        with pytest.raises(TodoError, match="under itself"):
            ops.place(txn, h1["id"], before=sub["id"])
    with store.transaction("test") as txn:
        ops.place(txn, x["id"], before=h2["id"])      # Inbox -> house, between h1 and h2
        ops.place(txn, sub["id"], after=h2["id"])     # subtask -> top level of house, last
    t = store.read()
    assert t[x["id"]]["list"] == "house" and _titles(store, None, "house") == ["h1", "x", "h2", "sub"]
    assert t[sub["id"]]["parent"] is None
    with store.transaction("test") as txn:
        ops.place(txn, h2["id"], before=sub["id"])    # same spot: still in order
        ops.move(txn, x["id"], h1["id"])               # re-parenting drops the old position
        ops.edit(txn, sub["id"], list="errands")       # so does changing list at the top level
    t = store.read()
    assert t[x["id"]]["position"] is None and t[sub["id"]]["position"] is None
    assert _titles(store, None, "house") == ["h1", "h2"]


def test_hand_order_through_the_cli(capsys):
    for n in ("one", "two", "three"):
        todo(capsys, "add", n, "--list", "house")
    code, t = todo(capsys, "move", "three", "--before", "one")
    assert code == 0 and t["position"] == 1
    code, rows = todo(capsys, "list"); rows = rows["tasks"]
    assert [r["title"] for r in rows] == ["three", "one", "two"]
    code, _ = todo(capsys, "move", "three", "--last")
    assert [r["title"] for r in todo(capsys, "list")[1]["tasks"]] == ["one", "two", "three"]
    code, group = todo(capsys, "unorder", "--list", "house")
    assert code == 0 and len(group) == 3 and all(g["position"] is None for g in group)
    code, err = todo(capsys, "move", "one", "--before", "one")
    assert code == 1 and "itself" in err["error"]
    ev = [e for e in Store().events() if e["op"] == "move"][-1]["id"]
    code, r = todo(capsys, "revert", ev)
    assert code == 0 and r["reverts"] == [ev]
    assert [r["title"] for r in todo(capsys, "list")[1]["tasks"]] == ["one", "two", "three"]


def test_archive_cascades_and_unarchive_restores(store):
    with store.transaction("test") as txn:
        a = ops.add(txn, "a")
        b = ops.add(txn, "b", parent=a["id"])
    with store.transaction("test") as txn:
        ops.archive(txn, a["id"])
    assert all(t["archived"] for t in store.read().values())
    with store.transaction("test") as txn:
        ops.unarchive(txn, a["id"])
    assert not any(t["archived"] for t in store.read().values())


# --- names ---------------------------------------------------------------------

def test_ambiguous_name_lists_candidates(capsys):
    todo(capsys, "add", "things to polish")
    todo(capsys, "add", "polish the widgets")
    code, out = todo(capsys, "done", "POLISH")
    assert code == 1
    assert sorted(c["title"] for c in out["candidates"]) == ["polish the widgets", "things to polish"]
    cli.main(["done", "polish"])
    err = capsys.readouterr().err
    assert "matches 2 tasks" in err and "polish the widgets" in err


def test_name_resolution_rules(store):
    with store.transaction("test") as txn:
        a = ops.add(txn, "Polish")
        b = ops.add(txn, "polish the widgets")
        c = ops.add(txn, "Vacuum")
    tasks = store.read()
    assert resolve(tasks, "polish")["id"] == a["id"]        # exact title beats fragment
    assert resolve(tasks, "WIDGETS")["id"] == b["id"]
    assert resolve(tasks, c["id"].upper())["id"] == c["id"]  # id, any case
    with pytest.raises(TodoError, match="no task"):
        resolve(tasks, "dishes")


def test_prefer_narrows_ambiguity(store):
    with store.transaction("test") as txn:
        ops.add(txn, "dishes morning")
        b = ops.add(txn, "dishes evening")
        ops.complete(txn, b["id"])
    tasks = store.read()
    assert resolve(tasks, "dishes", prefer="done")["id"] == b["id"]
    with pytest.raises(TodoError):
        resolve(tasks, "dishes")


def test_archived_tasks_only_by_id(store):
    with store.transaction("test") as txn:
        a = ops.add(txn, "old thing")
        ops.archive(txn, a["id"])
    tasks = store.read()
    with pytest.raises(TodoError):
        resolve(tasks, "old thing")
    assert resolve(tasks, a["id"])["id"] == a["id"]


# --- dates ---------------------------------------------------------------------

def test_parse_due():
    sun = D("2026-11-15")  # a Sunday
    assert parse_due("today", sun) == "2026-11-15"
    assert parse_due("tomorrow", sun) == "2026-11-16"
    assert parse_due("+3d", sun) == "2026-11-18"
    assert parse_due("+2w", sun) == "2026-11-29"
    assert parse_due("+1m", sun) == "2026-12-15"
    assert parse_due("friday", sun) == "2026-11-20"
    assert parse_due("sun", sun) == "2026-11-15"
    assert parse_due("2026-12-01", sun) == "2026-12-01"
    assert parse_due("2026-12-01T09:00", sun) == "2026-12-01T09:00"
    assert parse_due("tomorrow 9:05", sun) == "2026-11-16T09:05"
    for bad in ("someday", "2026-13-01", "tomorrow 25:00", "+0d"):
        with pytest.raises(DateError):
            parse_due(bad, sun)


def test_intervals():
    assert parse_interval("3 weeks") == "3w"
    assert parse_interval("weekly") == "1w"
    assert add_interval(D("2024-02-29"), "1y") == D("2025-02-28")
    with pytest.raises(DateError):
        parse_interval("3 fortnights")


# --- store ---------------------------------------------------------------------

def test_events_record_source_and_changes(store, capsys):
    cli.main(["--source", "keep", "add", "x"])
    capsys.readouterr()
    cli.main(["edit", "x", "--title", "y", "--tag", "a"])
    evs = store.events()
    assert [(e["op"], e["source"]) for e in evs] == [("add", "keep"), ("edit", "cli")]
    assert evs[1]["changes"][evs[1]["task"]]["title"] == ["x", "y"]


def test_failed_transaction_writes_nothing(store):
    with store.transaction("test") as txn:
        ops.add(txn, "kept")
    with pytest.raises(TodoError), store.transaction("test") as txn:
        ops.add(txn, "lost")
        raise TodoError("boom")
    assert [t["title"] for t in store.read().values()] == ["kept"]
    assert len(store.events()) == 1


def test_unknown_source_rejected(store):
    with pytest.raises(TodoError, match="unknown source"):
        with store.transaction("martians"):
            pass


def _add_many(data_dir, n, tag):
    s = Store(data_dir)
    for i in range(n):
        with s.transaction("test") as txn:
            ops.add(txn, f"{tag} {i}")


def test_concurrent_writers_lose_nothing(data_dir):
    procs = [multiprocessing.Process(target=_add_many, args=(data_dir, 25, f"p{k}")) for k in range(4)]
    for p in procs:
        p.start()
    for p in procs:
        p.join()
    s = Store(data_dir)
    assert len(s.read()) == 100
    assert len(s.events()) == 100


# --- CLI odds and ends -----------------------------------------------------------

def test_edit_flags(capsys, monkeypatch):
    todo(capsys, "add", "vacuum", "--tag", "house")
    _, t = todo(capsys, "edit", "vacuum", "--every", "2w", "--due", "2026-11-20", "--tag", "floor",
                "--untag", "house", "--add-note", "upstairs too", "--assign", "claude", "--cwd", "/tmp")
    assert t["repeat"] == {"every": "2w", "from": "completion"}
    assert (t["due"], t["tags"], t["notes"], t["assignee"]) == ("2026-11-20", ["floor"], "upstairs too", "claude")
    _, t = todo(capsys, "edit", "vacuum", "--from-due")
    assert t["repeat"]["from"] == "due"
    _, t = todo(capsys, "edit", "vacuum", "--every", "none", "--due", "none", "--assign", "none")
    assert (t["repeat"], t["due"], t["assignee"]) == (None, None, None)
    assert todo(capsys, "edit", "vacuum")[0] == 1  # nothing to change


def test_list_filters(capsys):
    todo(capsys, "add", "a", "--list", "house", "--tag", "x")
    todo(capsys, "add", "b", "--list", "work", "--assign", "claude")
    assert [r["title"] for r in todo(capsys, "list", "--list", "HOUSE")[1]["tasks"]] == ["a"]
    assert [r["title"] for r in todo(capsys, "list", "--tag", "x")[1]["tasks"]] == ["a"]
    assert [r["title"] for r in todo(capsys, "list", "--assigned", "claude")[1]["tasks"]] == ["b"]


def test_list_not_tag_drops_subtasks_too(capsys):
    todo(capsys, "add", "piano app", "--tag", "fun")
    todo(capsys, "add", "keys", "--parent", "piano app")
    todo(capsys, "add", "taxes")
    assert [r["title"] for r in todo(capsys, "list", "--not-tag", "FUN")[1]["tasks"]] == ["taxes"]


def test_subtask_inherits_list(capsys):
    todo(capsys, "add", "garage", "--list", "house")
    _, t = todo(capsys, "add", "shelves", "--parent", "garage")
    assert t["list"] == "house"


def test_log_and_done_at(capsys, monkeypatch):
    todo(capsys, "add", "mop", "--every", "1w", "--due", "2026-11-01")
    todo(capsys, "done", "mop", "--at", "2026-11-03", today="2026-11-09", monkeypatch=monkeypatch)
    _, t = todo(capsys, "show", "mop")
    assert t["due"] == "2026-11-10"
    _, hist = todo(capsys, "log", "mop")
    assert [h["completed_on"] for h in hist] == ["2026-11-03"]


def test_bin_todo_wrapper(data_dir):
    out = subprocess.run([str(ROOT / "bin" / "todo"), "--json", "add", "ZZ test wrapper"],
                         capture_output=True, text=True, check=True).stdout
    assert json.loads(out)["title"] == "ZZ test wrapper"
    assert (data_dir / "tasks.json").exists()
    assert not (ROOT / "data" / "tasks.json").exists() or "ZZ test wrapper" not in (ROOT / "data" / "tasks.json").read_text()


# --- snooze ("not today") -----------------------------------------------------

def test_snooze_repeating_task_keeps_due_and_comes_back_late(store, capsys, monkeypatch):
    from magictodo.views import select
    with store.transaction("test") as txn:
        t = ops.add(txn, "clean toilets", due="2026-11-09", repeat=ops.make_repeat("3w"))
        ops.add(txn, "scrub the bowl", parent=t["id"], due="2026-11-09")
    code, out = todo(capsys, "snooze", "toilets", "sat", today="2026-11-09", monkeypatch=monkeypatch)
    assert code == 0 and out["due"] == "2026-11-09" and out["hide_until"] == "2026-11-14"
    tasks = store.read()
    for day, due_ids in [("2026-11-09", 0), ("2026-11-13", 0), ("2026-11-14", 2)]:
        assert len(select(tasks, D(day), due=True)) == due_ids   # the subtask hides with it
    assert [e["op"] for e in store.events()][-1] == "snooze"
    assert not ops.completions(store.events(), t["id"])          # not counted as done
    # back on the 14th, late; done on the 16th: next due is 3 weeks after the 16th
    code, out = todo(capsys, "done", "toilets", today="2026-11-16", monkeypatch=monkeypatch)
    assert out["due"] == "2026-12-07" and out["hide_until"] == "2026-12-07"


def test_snooze_dates_and_refusals(store, capsys, monkeypatch):
    from magictodo.dates import parse_snooze
    mon = D("2026-11-09")  # a Monday
    assert parse_snooze(None, mon) == D("2026-11-10")
    assert parse_snooze("3d", mon) == parse_snooze("+3d", mon) == D("2026-11-12")
    assert parse_snooze("weekend", mon) == parse_snooze("saturday", mon) == D("2026-11-14")
    assert parse_snooze("next week", mon) == parse_snooze("mon", mon) == D("2026-11-16")  # not today
    assert parse_snooze("2026-11-20", mon) == D("2026-11-20")
    assert parse_snooze("weekend", D("2026-11-14")) == D("2026-11-21")
    for bad in ("today", "yesterday", "2026-11-01", "blah"):
        with pytest.raises(DateError):
            parse_snooze(bad, mon)
    with store.transaction("test") as txn:
        ops.add(txn, "buy milk", due="2026-11-09")
    todo(capsys, "done", "milk", today="2026-11-09", monkeypatch=monkeypatch)
    code, out = todo(capsys, "snooze", "milk")
    assert code == 1 and "done" in out["error"]


def test_unsnooze_restores_previous_hide_date(store, capsys, monkeypatch):
    with store.transaction("test") as txn:
        t = ops.add(txn, "change sheets", due="2026-11-09")
    todo(capsys, "snooze", "sheets", today="2026-11-09", monkeypatch=monkeypatch)
    todo(capsys, "snooze", "sheets", "next week", today="2026-11-09", monkeypatch=monkeypatch)
    code, out = todo(capsys, "unsnooze", "sheets")
    assert out["hide_until"] == "2026-11-10"
    code, out = todo(capsys, "unsnooze", "sheets")
    assert out["hide_until"] is None and out["due"] == "2026-11-09"
    code, out = todo(capsys, "unsnooze", "sheets")
    assert code == 1 and "no snooze" in out["error"]


# --- moving a due date moves the hiding with it ---------------------------------

def _edit_due(store, tid, due, today="2026-11-17", **more):
    with store.transaction("test") as txn:
        t = ops.edit(txn, tid, today=D(today), due=due, **more)
    return t["due"], t["hide_until"]


def test_moving_resting_chore_earlier_unhides_it(store):
    with store.transaction("test") as txn:
        t = ops.add(txn, "clean toilets", due="2026-11-10", repeat=ops.make_repeat("3w"))
        ops.complete(txn, t["id"], at=D("2026-11-10"), today=D("2026-11-10"))
    assert store.read()[t["id"]]["hide_until"] == "2026-12-01"
    assert _edit_due(store, t["id"], "2026-11-24") == ("2026-11-24", "2026-11-24")   # earlier: rests until then
    assert _edit_due(store, t["id"], "2026-11-17") == ("2026-11-17", None)           # today: not hidden
    with store.transaction("test") as txn:
        ops.edit(txn, t["id"], today=D("2026-11-17"), due="2026-11-30", hide_until="2026-11-30")
    assert _edit_due(store, t["id"], "2026-11-16") == ("2026-11-16", None)           # past: not hidden


def test_moving_resting_chore_later_keeps_resting(store):
    with store.transaction("test") as txn:
        t = ops.add(txn, "clean toilets", due="2026-11-20", repeat=ops.make_repeat("3w"))
        ops.edit(txn, t["id"], hide_until="2026-11-20")
    assert _edit_due(store, t["id"], "2026-11-27") == ("2026-11-27", "2026-11-27")


def test_moving_snoozed_task_earlier_clamps_and_later_keeps(store):
    with store.transaction("test") as txn:
        t = ops.add(txn, "change sheets", due="2026-11-16")
        ops.edit(txn, t["id"], hide_until="2026-11-25")      # snoozed, still due the 16th
    assert _edit_due(store, t["id"], "2026-11-30") == ("2026-11-30", "2026-11-25")   # later: snooze kept
    assert _edit_due(store, t["id"], "2026-11-20") == ("2026-11-20", "2026-11-20")   # earlier than the snooze end
    assert _edit_due(store, t["id"], "2026-11-17") == ("2026-11-17", None)


def test_moving_never_hidden_task_changes_only_due(store):
    with store.transaction("test") as txn:
        t = ops.add(txn, "buy milk", due="2026-11-20")
    assert _edit_due(store, t["id"], "2026-11-18") == ("2026-11-18", None)
    assert _edit_due(store, t["id"], "2026-11-30") == ("2026-11-30", None)


def test_edit_setting_both_fields_is_taken_as_given(store):
    with store.transaction("test") as txn:
        t = ops.add(txn, "clean toilets", due="2026-11-20", repeat=ops.make_repeat("3w"))
        ops.edit(txn, t["id"], hide_until="2026-11-20")
    assert _edit_due(store, t["id"], "2026-11-18", hide_until="2026-11-25") == ("2026-11-18", "2026-11-25")


def test_cli_edit_due_moves_hiding(store, capsys, monkeypatch):
    with store.transaction("test") as txn:
        t = ops.add(txn, "clean toilets", due="2026-12-01", repeat=ops.make_repeat("3w"))
        ops.edit(txn, t["id"], hide_until="2026-12-01")
    code, out = todo(capsys, "edit", "toilets", "--due", "2026-11-19", today="2026-11-17", monkeypatch=monkeypatch)
    assert code == 0 and (out["due"], out["hide_until"]) == ("2026-11-19", "2026-11-19")
