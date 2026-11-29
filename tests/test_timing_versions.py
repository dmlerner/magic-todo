"""magictodo/timing_versions.py: every predictor version replayed on the same work."""

import sys

from magictodo import timing, timing_versions as tv
from tests.test_timing_influx import data


def test_predictor_text_isolates_the_class():
    src = "x = 1\nclass Predictor:\n    a = 2\n\n\ndef predictor(d):\n    pass\n"
    assert tv.predictor_text(src) == "class Predictor:\n    a = 2\n\n\n"
    assert tv.predictor_text("x = 1\n") == ""


def test_load_predictor_runs_an_old_version_in_the_package():
    src = (tv.ROOT / tv.REL).read_text().replace("class Predictor:", "class Predictor:\n    OLD = True", 1)
    cls = tv.load_predictor({"rev": "test0001", "src": src})
    try:
        assert cls is not timing.Predictor and cls.OLD
        rows = timing.backtest_rows(data(), predictor_cls=cls)
        assert rows and all("err" in r for r in rows)
    finally:
        sys.modules.pop("magictodo._timing_test0001", None)
    assert tv.load_predictor({"rev": "x", "src": (tv.ROOT / tv.REL).read_text()}) is timing.Predictor


def test_score():
    assert tv.score([]) == {"n": 0, "miss": None, "within_2x": None}
    s = tv.score([{"err": 0.0}, {"err": 1.0}, {"err": 2.0}])
    assert s == {"n": 3, "miss": 2.0, "within_2x": 0.67}


def test_as_made_uses_the_version_live_at_done():
    r = lambda task, done, err: {"task": task, "done": done, "kind": "claude", "err": err}
    v1 = {"date": "2026-11-15T00:00:00-08:00", "label": "v1"}
    v2 = {"date": "2026-11-16T00:00:00-08:00", "label": "v2"}
    early, mid, late = "2026-11-14T12:00:00-08:00", "2026-11-15T12:00:00-08:00", "2026-11-16T12:00:00-08:00"
    mx = [(v1, [r("a", early, 1), r("b", mid, 1), r("c", late, 1)]),
          (v2, [r("a", early, 2), r("b", mid, 2), r("c", late, 2)])]
    out = tv.as_made(mx)
    assert [(x["task"], x["version"], x["err"], x["err_now"]) for x in out] == [("b", "v1", 1, 2), ("c", "v2", 2, 2)]


def test_replay_caches_on_the_samples(tmp_path):
    d = data()
    v = {"rev": "x", "src": (tv.ROOT / tv.REL).read_text()}
    rows = tv.replay(d, v, tmp_path)
    assert len(list(tmp_path.iterdir())) == 1 and tv.replay(d, v, tmp_path) == rows


def big_data(n=70):
    """Enough steps that the walk refits only every few samples (the pool grows 5% between fits)."""
    from tests.test_timing_influx import call, done, task
    tasks = {f"s{i:03d}": task(f"s{i:03d}", f"Step number {i % 4} of {i % 7}", parent="jjjj") for i in range(n)}
    tasks["jjjj"] = task("jjjj", "A job", assignee="claude")
    events = [done(f"e{i}", f"s{i:03d}", i * 5 + 4 + (i % 3) * 2) for i in range(n)] + [done("ej", "jjjj", n * 5 + 20)]
    return timing.Data(tasks, events, [call("jjjj", 0, n * 5 + 20)])


def test_walk_resumes_anywhere():
    d = big_data()
    s = timing.backtest_samples(d)
    full = timing.backtest_walk(d, s)
    assert len(s) > 60 and [r for r in full if r] == timing.backtest_rows(d)
    for k in range(len(s) + 1):
        assert full[:k] + timing.backtest_walk(d, s, start=k) == full, k


def test_replay_resumes_from_the_first_changed_sample(tmp_path, monkeypatch):
    import json
    d = big_data()
    v = {"rev": "x", "src": (tv.ROOT / tv.REL).read_text()}
    rows = tv.replay(d, v, tmp_path)
    assert rows == timing.backtest_rows(d)
    starts = []
    walk = timing.backtest_walk
    monkeypatch.setattr(timing, "backtest_walk", lambda *a, start=0, **k: starts.append(start) or walk(*a, start=start, **k))
    assert tv.replay(d, v, tmp_path) == rows and starts == []          # nothing changed: no replay at all
    f = next(tmp_path.iterdir())
    hit = json.loads(f.read_text())
    n = len(hit["sigs"])
    f.write_text(json.dumps({**hit, "sigs": hit["sigs"][:n - 3], "rows": hit["rows"][:n - 3]}))
    assert tv.replay(d, v, tmp_path) == rows and starts == [n - 3]     # 3 new samples: only those
    hit = json.loads(f.read_text())
    hit["sigs"][10] = "changed"
    f.write_text(json.dumps(hit))
    assert tv.replay(d, v, tmp_path) == rows and starts[-1] == 10      # an edit in the middle: from there
    f.write_text(json.dumps({**hit, "code": "other"}))
    assert tv.replay(d, v, tmp_path) == rows and starts[-1] == 0       # other code: in full
    f.write_text("{torn")
    assert tv.replay(d, v, tmp_path) == rows and starts[-1] == 0


def test_live_rows_picks_the_live_version():
    live = {"src": (tv.ROOT / tv.REL).read_text()}
    old = {"src": "class Predictor:\n    old = 1\n"}
    assert tv.live_rows([(old, [1]), (live, [2])]) == [2]
    assert tv.live_rows([(old, [1])]) is None and tv.live_rows([]) is None
