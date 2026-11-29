"""bin/todo-timing-influx (magictodo/timing_influx.py): timing samples and the backtest as Influx line protocol."""

import json

from magictodo import timing, timing_influx as ti
from tests.test_timing import call, done, task


def data():
    tasks = {f"s{i:03d}": task(f"s{i:03d}", f"Step number {i % 3}", parent="jjjj") for i in range(12)}
    tasks["jjjj"] = task("jjjj", 'A "quoted" job, with commas', assignee="claude")
    events = [done(f"e{i}", f"s{i:03d}", i * 5 + 4) for i in range(12)] + [done("ej", "jjjj", 70)]
    return timing.Data(tasks, events, [call("jjjj", 0, 70)])


def test_line_escapes_and_skips_empty():
    assert ti.line("m", {"project": "a b,c=d", "x": None}, {"v": 1.5, "n": None, "s": 'say "hi"'},
                   "2026-11-15T10:00:00-08:00") == r'm,project=a\ b\,c\=d v=1.5,s="say \"hi\"" 1794765600'
    assert ti.line("m", {}, {"v": None}, "2026-11-15T10:00:00-08:00") is None
    assert ti.line("m", {}, {"ok": True, "no": False}, "2026-11-15T10:00:00+00:00").startswith("m ok=1i,no=0i ")


def test_points_cover_samples_and_backtest():
    pts = ti.points(data())
    samples = [p for p in pts if p.startswith("sample,")]
    backtest = [p for p in pts if p.startswith("backtest,")]
    assert len(samples) == 13 and backtest
    job = next(p for p in samples if "task=jjjj" in p)
    assert "kind=claude" in job and "active_s=4200.0" in job and r'title="A \"quoted\" job, with commas"' in job
    assert all("err=" in p and "within_2x=" in p for p in backtest)


CFG = {"url": "http://x", "org": "o", "bucket": "b", "token": "t"}


def _sent(monkeypatch, tmp_path):
    monkeypatch.setenv("MAGICTODO_STATE", str(tmp_path))
    sent = []
    monkeypatch.setattr(ti, "_req", lambda cfg, path, q, body, ctype, timeout=120: sent.append((path, q, body)))
    return sent


def _pt(task, project="p", **fields):
    return ti._point("sample", {"task": task, "project": project}, fields or {"v": 1.0}, "2026-11-15T10:00:00+00:00")


def test_push_writes_without_deleting_history(monkeypatch, tmp_path):
    """MTD-xis73u: a delete over all time took >30 s and timed out most runs; a plain push never sends one."""
    sent = _sent(monkeypatch, tmp_path)
    ti.push(CFG, [_pt("a"), _pt("b")])
    assert [s[0] for s in sent] == ["/api/v2/write"]
    assert sent[0][1]["precision"] == "s" and sent[0][2].decode().splitlines() == [_pt("a")[1], _pt("b")[1]]
    sent.clear()
    assert ti.push(CFG, [_pt("a"), _pt("b")]) == {"written": 2, "stale_deleted": 0, "full": False}
    assert [s[0] for s in sent] == ["/api/v2/write"]


def test_push_deletes_only_stale_points_before_writing(monkeypatch, tmp_path):
    sent = _sent(monkeypatch, tmp_path)
    ti.push(CFG, [_pt("a"), _pt("b"), _pt("c", v=1.0, ratio=2.0)])
    sent.clear()
    # b moved project, c lost a field (a rewrite would merge and keep it), a is unchanged
    n = ti.push(CFG, [_pt("a"), _pt("b", project="q"), _pt("c", v=1.0)])
    assert n["stale_deleted"] == 2
    assert [s[0] for s in sent] == ["/api/v2/delete"] * 2 + ["/api/v2/write"]
    preds = sorted(json.loads(s[2])["predicate"] for s in sent[:2])
    assert preds == ['_measurement="sample" AND project="p" AND task="b"',
                     '_measurement="sample" AND project="p" AND task="c"']
    body = json.loads(sent[0][2])
    assert (body["start"], body["stop"]) == ("2026-11-15T10:00:00Z", "2026-11-15T10:00:01Z")


def test_push_full_deletes_each_measurement(monkeypatch, tmp_path):
    sent = _sent(monkeypatch, tmp_path)
    ti.push(CFG, [_pt("a")], full=True)
    assert [s[0] for s in sent] == ["/api/v2/delete"] * len(ti.MEASUREMENTS) + ["/api/v2/write"]
    assert json.loads(sent[0][2])["predicate"] == '_measurement="sample"'


def test_delete_predicate_quotes_values():
    k = _pt('x"y\\z')[0]
    assert ti.delete_body(k)["predicate"] == '_measurement="sample" AND project="p" AND task="x\\"y\\\\z"'


def test_points_with_versions():
    from magictodo import timing_versions as tv
    d = data()
    src = (tv.ROOT / tv.REL).read_text()   # the live Predictor stands in for both versions
    old = {"rev": "aaaa", "date": "2026-11-15T00:00:00-08:00", "label": "v1", "desc": "", "src": src}
    new = {**old, "rev": "bbbb", "date": "2026-11-15T10:20:00-08:00", "label": "v2"}
    mx = tv.matrix(d, [old, new], cache=None)
    pts = ti.points(d, mx)
    scores = [p for p in pts if p.startswith("version_score,")]
    made = [p for p in pts if p.startswith("as_made,")]
    assert any("version=v1" in p for p in scores) and any("version=v2" in p for p in scores)
    assert made and all("err_now=" in p for p in made)
    # each item is scored by the version live when it finished
    assert any("version=v1" in p for p in made) and any("version=v2" in p for p in made)
