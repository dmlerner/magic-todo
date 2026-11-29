"""Past work (magictodo/pastwork.py, todo 3rkw): `todo search` over titles, notes, Claude's results and
named files, done and archived tasks too; scratch memory goes to life/'s. Temp data only."""

import json
from pathlib import Path

import pytest

from magictodo import cli, dispatch, ops, pastwork
from magictodo.model import TodoError
from magictodo.store import Store


@pytest.fixture
def store(tmp_path, monkeypatch):
    monkeypatch.setenv("MAGICTODO_DATA", str(tmp_path / "data"))
    monkeypatch.setenv("MAGICTODO_STATE", str(tmp_path / "state"))
    monkeypatch.setenv("MAGICTODO_TODAY", "2026-11-09")
    s = Store(tmp_path / "data")
    with s.transaction("test") as txn:
        a = ops.add(txn, "ZZ test fresh air for the house", tid="aaaa")
        b = ops.add(txn, "ZZ test cruise options", tid="bbbb", assignee_cwd=str(tmp_path / "life" / "travel"))
        ops.add(txn, "ZZ test unrelated chore", tid="cccc", notes="mop the floor")
        ops.edit(txn, a["id"], assignee_result="Found an ERV that brings in outside air quietly.")
        ops.edit(txn, b["id"], assignee_result="Example Cruise from Port city, $1,000 balcony.")
    with s.transaction("test") as txn:
        ops.archive(txn, "bbbb")
    s.add_artifact("aaaa", "aaaa@new", "file", "/life/house/docs/fresh-air-ventilation.md", "Fresh-air options")
    (tmp_path / "state" / "work" / "aaaa").mkdir(parents=True)
    (tmp_path / "state" / "work" / "aaaa" / "notes.md").write_text("x")
    return s


def ids(r):
    return [h["id"] for h in r["results"]]


def test_finds_results_files_and_archived(store):
    assert ids(pastwork.search(store, "erv")) == ["aaaa"]                 # only in the result
    assert ids(pastwork.search(store, "ventilation")) == ["aaaa"]         # only in a named file's path
    assert ids(pastwork.search(store, "port city")) == ["bbbb"]           # an archived task
    assert ids(pastwork.search(store, "mop")) == ["cccc"]                 # notes
    assert ids(pastwork.search(store, "erv cruise")) == []                # every word must match


def test_hit_says_where_the_work_is(store, tmp_path):
    h = pastwork.search(store, "fresh air")["results"][0]
    assert h["folder"] == str(tmp_path / "state" / "work" / "aaaa")      # its scratch folder, still there
    assert h["files"] == [{"label": "Fresh-air options", "path": "/life/house/docs/fresh-air-ventilation.md"}]
    assert h["result"].startswith("Found an ERV")
    s = pastwork.search(store, "example")["results"][0]
    assert s["status"] == "archived" and "snippet" in s and "Example" in s["snippet"]


def test_ranking_title_then_phrase_then_scattered(store):
    with store.transaction("test") as txn:
        ops.add(txn, "ZZ test garden", tid="dddd", notes="the outside air temperature log")
        ops.add(txn, "ZZ test patio", tid="eeee", notes="air out the outside cushions")
    r = ids(pastwork.search(store, "outside air"))
    assert r.index("dddd") < r.index("eeee")                              # the phrase beats scattered words
    assert ids(pastwork.search(store, "fresh air"))[0] == "aaaa"          # both words in the title first


def test_regex_and_empty(store):
    assert set(ids(pastwork.search(store, "/example|erv/"))) == {"aaaa", "bbbb"}
    with pytest.raises(TodoError):
        pastwork.search(store, "   ")


def test_cli(store, capsys):
    cli.main(["search", "erv"])
    out = capsys.readouterr().out
    assert out.startswith("aaaa  [open") and "file: /life/house/docs/fresh-air-ventilation.md" in out
    cli.main(["search", "--json", "nothing-like-this"])
    assert json.loads(capsys.readouterr().out)["results"] == []


def test_scratch_memory_links_only_the_live_scratch_root(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(dispatch.share, "link_memory", lambda main, cwd: calls.append((main, cwd)))
    dispatch.link_scratch_memory(tmp_path / "state" / "work" / "zzzz")    # a test's scratch: left alone
    assert calls == []
    live = dispatch.LIVE_SCRATCH / "zzzz"
    dispatch.link_scratch_memory(live)
    assert calls == [(Path(dispatch.LIFE), live)]
