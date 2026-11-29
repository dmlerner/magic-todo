"""rotate.py: log gzip/delete rules and the http roll-up, on temp dirs only."""

import gzip
import json
import os
import time

from magictodo import metrics, rotate

DAY = 86400


def mk(d, name, age_days, text="x\n"):
    p = d / name
    p.write_text(text)
    t = time.time() - age_days * DAY
    os.utime(p, (t, t))
    return p


def test_logs_gzip_delete_and_keep_open(tmp_path):
    mk(tmp_path, "aaaa_new-1.jsonl", 1)
    mk(tmp_path, "bbbb_new-1.jsonl", 20, '{"a": 1}\n')
    mk(tmp_path, "cccc_new-1.jsonl", 100)
    mk(tmp_path, "dddd_new-1.jsonl", 100)
    mk(tmp_path, "eeee_new-1.jsonl.gz", 20)
    dry = rotate.rotate_logs(tmp_path, {"dddd"}, dry_run=True)
    assert (dry["gzipped"], dry["deleted"], dry["kept_open"]) == (1, 1, 1)
    assert (tmp_path / "cccc_new-1.jsonl").exists()
    r = rotate.rotate_logs(tmp_path, {"dddd"})
    assert (r["gzipped"], r["deleted"], r["kept_open"]) == (1, 1, 1)
    assert not (tmp_path / "cccc_new-1.jsonl").exists() and (tmp_path / "dddd_new-1.jsonl").exists()
    assert not (tmp_path / "bbbb_new-1.jsonl").exists()
    assert gzip.open(tmp_path / "bbbb_new-1.jsonl.gz", "rt").read() == '{"a": 1}\n'
    assert (tmp_path / "aaaa_new-1.jsonl").exists()


def test_backfill_reads_gzipped_stream(tmp_path):
    ev = {"type": "result", "subtype": "success", "is_error": False, "result": "ok", "total_cost_usd": 1.0,
          "usage": {}, "modelUsage": {}}
    with gzip.open(tmp_path / "abcd_new-1.jsonl.gz", "wt") as f:
        f.write(json.dumps(ev) + "\n")
    assert metrics.backfill(tmp_path, {}, tmp_path / "m.db") == 1
    row = metrics.connect(tmp_path / "m.db").execute("SELECT log_stem, cost_usd FROM claude_calls").fetchone()
    assert (row[0], row[1]) == ("abcd_new-1", 1.0)


def test_prune_http_rolls_up(tmp_path):
    db = tmp_path / "m.db"
    c = metrics.connect(db)
    for ts in ("2020-01-01T10:00:00.000+00:00", "2020-01-01T11:00:00.000+00:00"):
        c.execute("INSERT INTO http (ts, method, route, status, ms, bytes, source) VALUES (?,?,?,?,?,?,?)",
                  (ts, "GET", "/api/x", 200, 5, 10, "app"))
    c.execute("INSERT INTO http (ts, method, route, status, ms, bytes) VALUES (?,?,?,?,?,?)",
              (metrics.now(), "GET", "/api/x", 200, 1, 1))
    assert metrics.prune_http(90, dry_run=True, path=db)["rows"] == 2
    assert c.execute("SELECT COUNT(*) FROM http").fetchone()[0] == 3
    assert metrics.prune_http(90, path=db)["rows"] == 2
    assert c.execute("SELECT COUNT(*) FROM http").fetchone()[0] == 1
    assert tuple(c.execute("SELECT day, n, total_ms, total_bytes FROM http_daily").fetchone()) == ("2020-01-01", 2, 10.0, 20)
    assert metrics.prune_http(90, path=db)["rows"] == 0


def test_work_report_flags_only_unreferenced_closed(tmp_path):
    for n in ("aaaa", "bbbb", "cccc", "dddd"):
        (tmp_path / n).mkdir()
        (tmp_path / n / "f").write_text("hello")
    tasks = {"aaaa": {"status": "open"}, "bbbb": {"status": "done"}, "cccc": {"status": "done"}}
    arts = [{"kind": "file", "target": str(tmp_path / "bbbb" / "f")}]
    rows = {r["id"]: r for r in rotate.report_work(tmp_path, tasks, arts)}
    assert [rows[k]["candidate"] for k in ("aaaa", "bbbb", "cccc", "dddd")] == [False, False, True, True]


# --- shares of finished tasks (docs/parallel-jobs.md "Cleanup") ----------------------------------

def _sl(cwd, *args):
    import subprocess
    return subprocess.run(["sl", *args], cwd=str(cwd), capture_output=True, text=True, check=True).stdout


def _iso(days_ago):
    import datetime as dt
    return (dt.datetime.now().astimezone() - dt.timedelta(days=days_ago)).isoformat(timespec="seconds")


def test_clean_shares_deletes_only_finished_landed_clean_ones(tmp_path, monkeypatch):
    import json as _json

    from magictodo import share
    share.repo_root.cache_clear()
    root = tmp_path / "shares"
    monkeypatch.setattr(share, "shares_root", lambda: root)
    repo = tmp_path / "proj"
    repo.mkdir()
    _sl(repo, "init", "-q")
    (repo / "a.txt").write_text("a\n")
    (repo / ".todo-parallel.json").write_text(_json.dumps({"max": 2, "links": ["venv"]}))
    _sl(repo, "add", "-q", ".")
    _sl(repo, "commit", "-qm", "base")
    (repo / "venv").mkdir()
    names = ["done", "recent", "open", "ahead", "dirty", "untracked", "busy", "gone", "archived"]
    sh = {n: share.ensure(repo, n) for n in names}
    for n in names:   # an old share whose link is not ignored yet still goes
        (sh[n] / ".sl" / "config").write_text((sh[n] / ".sl" / "config").read_text().replace("ignore.share", "x"))
    assert _sl(sh["done"], "status") == "? venv\n"
    (sh["ahead"] / "a.txt").write_text("job\n")
    _sl(sh["ahead"], "commit", "-qm", "job's work, not landed")
    (sh["dirty"] / "a.txt").write_text("half done\n")
    (sh["untracked"] / "notes.md").write_text("only here\n")
    old = time.time() - 30 * DAY
    os.utime(sh["gone"], (old, old))
    done = {"status": "done", "completed": _iso(8), "archived": None}
    tasks = {n: dict(done) for n in names if n != "gone"}
    tasks["recent"]["completed"] = _iso(2)
    tasks["open"] = {"status": "open", "completed": None, "archived": None}
    tasks["archived"] = {"status": "open", "completed": None, "archived": _iso(9)}
    runs = {"busy@1": {"task": "busy", "share": str(sh["busy"]), "status": "running"}}

    dry = rotate.clean_shares(root, tasks, runs, dry_run=True)
    assert all(p.exists() for p in sh.values())
    why = {r["id"]: r["why"] for r in dry}
    assert {r["id"] for r in dry if r["deleted"]} == {"done", "gone", "archived"}
    assert why["recent"] == "task finished 2 d ago" and why["open"] == "task open"
    assert why["ahead"] == "1 unlanded commit(s)" and why["busy"].startswith("a run is going")
    assert "a.txt" in why["dirty"] and "notes.md" in why["untracked"]

    rotate.clean_shares(root, tasks, runs)
    assert {n for n, p in sh.items() if not p.exists()} == {"done", "gone", "archived"}
    assert (repo / "venv").is_dir() and (repo / ".sl").is_dir()   # the link's target and the store stay
    assert (root / share.project_key(repo) / "_bin").is_dir()     # the pb shim stays
    assert share.ensure(repo, "done").is_dir()                    # made again if the task runs there again
