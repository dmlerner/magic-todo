"""Snapshots and restore. Always against a temp data dir."""

import datetime as dt
import json

import pytest

from magictodo import cli, snapshot
from magictodo.model import TodoError
from magictodo.store import Store

D = dt.date.fromisoformat


@pytest.fixture(autouse=True)
def data_dir(tmp_path, monkeypatch):
    d = tmp_path / "data"
    monkeypatch.setenv("MAGICTODO_DATA", str(d))
    monkeypatch.delenv("MAGICTODO_TODAY", raising=False)
    return d


def add(title):
    assert cli.main(["add", title]) == 0


def test_no_data_is_an_error(data_dir):
    with pytest.raises(TodoError):
        snapshot.snapshot(data_dir, D("2026-11-09"))


def test_snapshot_skips_when_unchanged_and_never_overwrites(data_dir, capsys):
    add("ZZ test one")
    first = snapshot.snapshot(data_dir, D("2026-11-09"))
    assert first == data_dir / "snapshots" / "2026-11-09"
    assert (first / "tasks.json").read_bytes() == (data_dir / "tasks.json").read_bytes()
    assert (first / "events.jsonl").read_bytes() == (data_dir / "events.jsonl").read_bytes()

    assert snapshot.snapshot(data_dir, D("2026-11-09")) is None
    assert snapshot.snapshot(data_dir, D("2026-11-10")) is None  # unchanged across days too

    add("ZZ test two")
    second = snapshot.snapshot(data_dir, D("2026-11-09"))
    assert second.name == "2026-11-09.2"
    assert "ZZ test two" not in (first / "tasks.json").read_text()  # first left alone
    add("ZZ test three")
    third = snapshot.snapshot(data_dir, D("2026-11-11"))
    assert [p.name for p in snapshot.list_snapshots(data_dir)] == [
        "2026-11-09", "2026-11-09.2", "2026-11-11"]
    assert snapshot.snapshot(data_dir, D("2026-11-12")) is None  # compares to the newest
    assert not list((data_dir / "snapshots").glob(".*"))  # no temp dirs left behind
    assert third.is_dir()


def test_snapshot_is_ignored_by_the_store(data_dir, capsys):
    add("ZZ test one")
    snapshot.snapshot(data_dir)
    assert len(Store(data_dir).read()) == 1


def test_restore_round_trip(data_dir, tmp_path, capsys):
    add("ZZ test one")
    add("ZZ test two")
    snapshot.snapshot(data_dir, D("2026-11-09"))
    add("ZZ test later")  # not in the snapshot
    capsys.readouterr()
    out = tmp_path / "restored"
    assert cli.main(["--json", "restore", "--from", "2026-11-09", "--to", str(out)]) == 0
    res = json.loads(capsys.readouterr().out)
    assert res["tasks"] == 2 and res["open"] == 2
    titles = sorted(t["title"] for t in Store(out).read().values())
    assert titles == ["ZZ test one", "ZZ test two"]
    assert len(Store(out).events()) == 2
    assert len(Store(data_dir).read()) == 3  # live untouched


def test_restore_refuses_live_dir_and_nonempty_dest(data_dir, tmp_path, monkeypatch, capsys):
    add("ZZ test one")
    snap = snapshot.snapshot(data_dir)
    before = (data_dir / "tasks.json").read_bytes()
    with pytest.raises(TodoError, match="live data dir"):
        snapshot.restore(snap, data_dir, data_dir)
    # the live dir reached through a symlink is still the live dir
    link = tmp_path / "link"
    link.symlink_to(data_dir)
    assert cli.main(["restore", "--from", str(snap), "--to", str(link)]) == 1
    assert "live data dir" in capsys.readouterr().err
    assert (data_dir / "tasks.json").read_bytes() == before

    dest = tmp_path / "dest"
    snapshot.restore(snap, dest, data_dir)
    with pytest.raises(TodoError, match="already has"):
        snapshot.restore(snap, dest, data_dir)


def test_restore_unknown_snapshot(data_dir, tmp_path):
    with pytest.raises(TodoError, match="no snapshot"):
        snapshot.restore("1999-01-01", tmp_path / "x", data_dir)


# --- MTD-qm4a31: smaller .db copies -------------------------------------------------------

import gzip
import sqlite3

from magictodo.store import BACKUP_NAME, STEP_TRIM_CHARS


def step_count(db):
    c = sqlite3.connect(db)
    try:
        return c.execute("SELECT count(*) FROM steps").fetchone()[0]
    finally:
        c.close()


def test_hourly_copy_leaves_out_steps_but_the_snapshot_keeps_them(data_dir):
    add("ZZ test one")
    s = Store(data_dir)
    s.add_step("abcd", "abcd@new", "tool", "Bash ls", {"tool": "Bash", "output": "x" * 5000})
    s.export(backup=True)
    assert step_count(data_dir / BACKUP_NAME) == 0
    snap = snapshot.snapshot(data_dir, D("2026-11-09"))
    assert step_count(snap / BACKUP_NAME) == 1
    assert len(Store(data_dir).steps()) == 1   # the live database is untouched


def test_prune_keeps_the_db_of_the_newest_snapshots_only(data_dir):
    for i in range(1, 5):
        add(f"ZZ test {i}")
        snapshot.snapshot(data_dir, D(f"2026-11-1{i}"))
    gone = snapshot.prune_dbs(data_dir, keep=2)
    assert [p.parent.name for p in gone] == ["2026-11-11", "2026-11-12"]
    snaps = snapshot.list_snapshots(data_dir)
    assert [(p / BACKUP_NAME).exists() for p in snaps] == [False, False, True, True]
    assert all((p / "tasks.json").exists() and (p / "events.jsonl").exists() for p in snaps)
    assert snapshot.prune_dbs(data_dir, keep=2) == []


def test_trim_steps_archives_then_keeps_only_small_data(data_dir):
    add("ZZ test one")
    s = Store(data_dir)
    big = s.add_step("abcd", "abcd@new", "tool", "Bash ls",
                     {"tool": "Bash", "ok": True, "file": "/x", "input": {"command": "y" * 999}, "output": "z" * 999})
    res = s.add_step("abcd", "abcd@new", "result", "done", {"text": "r" * 999, "status": "done"})
    assert s.trim_steps() == 0   # nothing old yet
    later = dt.datetime.now() + dt.timedelta(days=15)
    assert s.trim_steps(now=later) == 1
    steps = {x["id"]: x for x in s.steps()}
    d = steps[big["id"]]["data"]
    assert d["tool"] == "Bash" and d["ok"] is True and d["file"] == "/x" and d["trimmed"] is True
    assert "input" not in d and d["output"] == "z" * STEP_TRIM_CHARS + "…"
    assert steps[big["id"]]["summary"] == "Bash ls"
    assert steps[res["id"]]["data"]["text"] == "r" * 999   # result steps stay whole
    [arch] = (s.db_path.parent / "steps-archive").glob("steps-*.jsonl.gz")
    [line] = gzip.decompress(arch.read_bytes()).decode().splitlines()
    row = json.loads(line)
    assert row["id"] == big["id"] and json.loads(row["data"])["input"]["command"] == "y" * 999
    assert s.trim_steps(now=later) == 0   # a trimmed step is not archived twice
