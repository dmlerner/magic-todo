"""Score every version of the time predictor on all finished work: is the predicting getting better?

Alex's question (todo dg6e): at wall-clock time t, what would the predictor have said about a job
done at t'? In full that is a matrix, code-as-of-t by job-at-t', which sounds quadratic to store. It
isn't, because only two things move a prediction over time:

- the data it had: the backtest already replays that exactly (each item is predicted only from
  what finished before it), so no stored history is needed;
- the code: `Predictor` changes only when timing.py is committed, a handful of times.

So the matrix is (versions of Predictor) x (finished items): each committed version of
`magictodo/timing.py` whose Predictor class differs from the one before is loaded from Sapling and
replayed over all of today's samples. Two read-outs come from it:

- per version: its score on the same items (the version's row of the matrix);
- "as made then": each item scored by the version that was live when it finished (the diagonal),
  which is what the app showed at the time, beside today's predictor on the same items.

Items that finished before the first version have no "then". The replay uses today's task data, so
an estimate or title edited after the fact is seen as edited; that is the one way "then" can differ
from what was really shown. Replays are cached per version, one row per sample beside a running hash
of the samples, so a run replays only the samples from the first changed one on (replay()), in
~/.local/share/magic-todo/timing-versions/.
"""

from __future__ import annotations

import hashlib
import importlib.util
import inspect
import json
import re
import subprocess
import sys
from pathlib import Path

from . import timing

ROOT = Path(__file__).resolve().parent.parent
REL = "magictodo/timing.py"
CACHE = Path.home() / ".local/share/magic-todo/timing-versions"


def predictor_text(src: str) -> str:
    """The Predictor class and the helpers it leans on: what decides a prediction."""
    m = re.search(r"^class Predictor\b.*?(?=^def predictor\b|\Z)", src, re.S | re.M)
    return m.group(0) if m else ""


def versions(root: Path = ROOT) -> list[dict]:
    """Oldest first: {"rev", "date", "label", "src"} for each commit of timing.py whose Predictor
    differs from the previous one, plus the working copy if it differs from the last commit."""
    out = subprocess.run(["sl", "log", "-T", "{node|short}\t{date|rfc3339date}\t{desc|firstline}\n", REL],
                         cwd=root, capture_output=True, text=True, check=True).stdout
    revs = [ln.split("\t", 2) for ln in out.splitlines() if ln.strip()][::-1]
    vs: list[dict] = []
    last = None
    for rev, date, desc in revs:
        src = subprocess.run(["sl", "cat", "-r", rev, REL], cwd=root, capture_output=True, text=True,
                             check=True).stdout
        body = predictor_text(src)
        if body and body != last:
            vs.append({"rev": rev, "date": date, "label": f"{date[:16].replace('T', ' ')} {rev[:4]}", "desc": desc, "src": src})
            last = body
    cur = (root / REL).read_text()
    if predictor_text(cur) != last:
        vs.append({"rev": "wdir", "date": timing.dt.datetime.now().astimezone().isoformat(timespec="seconds"),
                   "label": "working copy", "desc": "uncommitted", "src": cur})
    return vs


def load_predictor(v: dict):
    """The Predictor class of one version, loaded as a module inside the magictodo package so its
    relative imports resolve. The current version is the live module itself."""
    if v["rev"] == "wdir" or predictor_text(v["src"]) == predictor_text((ROOT / REL).read_text()):
        return timing.Predictor
    name = f"magictodo._timing_{v['rev']}"
    spec = importlib.util.spec_from_loader(name, loader=None)
    mod = importlib.util.module_from_spec(spec)
    mod.__package__ = "magictodo"
    sys.modules[name] = mod
    exec(compile(v["src"], f"{REL}@{v['rev']}", "exec"), mod.__dict__)
    return mod.Predictor


# The sample fields a prediction reads (old versions read only a task's id and title besides these):
# a cached row is reused while its sample and every earlier one hash the same.
SIG_FIELDS = ("task", "done", "kind", "title", "parent_title", "project", "active_s", "estimate_min", "estimate_by")


def sigs(samples: list[dict]) -> list[str]:
    """A running hash per sample: sigs[i] covers samples[:i+1], so the first mismatch with a cached
    list is where a replay has to resume."""
    h, out = hashlib.sha1(), []
    for s in samples:
        h.update(json.dumps([s.get(k) for k in SIG_FIELDS]).encode())
        out.append(h.hexdigest()[:16])
    return out


def _code(v: dict) -> str:
    """What else decides the rows: the source actually run (the whole live module for the live
    version) and the walk. A change to either replays that version in full, once."""
    if load_predictor(v) is timing.Predictor:
        src = (ROOT / REL).read_text()
    else:
        src = v["src"] + "".join(inspect.getsource(f) for f in
                                 (timing.backtest_walk, timing.backtest_samples, timing._refit))
    return hashlib.sha1((src + repr(SIG_FIELDS)).encode()).hexdigest()[:16]


def replay(data: timing.Data, v: dict, cache: Path | None = CACHE) -> list[dict]:
    """backtest_rows for one version, incrementally (todo MTD-rx4ogz): the cache keeps one row (or
    None) per sample beside the samples' running hash, and only the samples from the first changed
    one on are replayed. A newly finished item sorts near the end, so a run replays a handful of
    samples, not all of them (that was ~3.5 min of CPU every 15 min)."""
    samples = timing.backtest_samples(data)
    cur = sigs(samples)
    f = cache / f"{hashlib.sha1(predictor_text(v['src']).encode()).hexdigest()[:12]}.json" if cache else None
    code = _code(v)
    hit: dict = {}
    if f and f.exists():
        try:
            hit = json.loads(f.read_text())
        except ValueError:   # a torn or old-format file: replay in full
            hit = {}
    old_sigs, old_rows = hit.get("sigs") or [], hit.get("rows") or []
    start = 0
    if hit.get("code") == code and len(old_sigs) == len(old_rows):
        for a, b in zip(cur, old_sigs):
            if a != b:
                break
            start += 1
    if start == len(cur) == len(old_sigs):
        return [r for r in old_rows if r]
    per = old_rows[:start] + timing.backtest_walk(data, samples, predictor_cls=load_predictor(v), start=start)
    if f:
        f.parent.mkdir(parents=True, exist_ok=True)
        tmp = f.with_suffix(".tmp")
        tmp.write_text(json.dumps({"code": code, "rev": v["rev"], "sigs": cur, "rows": per}))
        tmp.replace(f)
    return [r for r in per if r]


def live_rows(mx: list[tuple[dict, list[dict]]]) -> list[dict] | None:
    """The live predictor's rows out of a matrix (it is the newest version), or None if it isn't there."""
    cur = predictor_text((ROOT / REL).read_text())
    for v, rows in reversed(mx):
        if predictor_text(v["src"]) == cur:
            return rows
    return None


def matrix(data: timing.Data, vs: list[dict] | None = None, cache: Path | None = CACHE) -> list[tuple[dict, list[dict]]]:
    """[(version, its backtest rows)], oldest version first. A version that no longer runs on
    today's data (its code expects something that changed) is skipped with a note on stderr."""
    out = []
    for v in vs if vs is not None else versions():
        try:
            out.append((v, replay(data, v, cache)))
        except Exception as e:   # an old version may not fit today's samples; the rest still count
            print(f"timing_versions: {v['label']} skipped: {e!r}", file=sys.stderr)
    return out


def score(rows: list[dict]) -> dict:
    """n, typical miss factor (2^median err) and within-2x share of some backtest rows."""
    if not rows:
        return {"n": 0, "miss": None, "within_2x": None}
    errs = sorted(r["err"] for r in rows)
    return {"n": len(rows), "miss": round(2 ** errs[len(errs) // 2], 2),
            "within_2x": round(sum(e <= 1 for e in errs) / len(errs), 2)}


def as_made(mx: list[tuple[dict, list[dict]]]) -> list[dict]:
    """The diagonal: each item scored by the version live when it finished (newest version whose
    commit is not later than the item's done time). Rows carry "version" and today's err as "err_now"."""
    if not mx:
        return []
    now = {(r["task"], r["done"]): r for r in mx[-1][1]}
    by_v = [(timing.parse(v["date"]), v, {(r["task"], r["done"]): r for r in rows}) for v, rows in mx]
    out = []
    for key, cur in now.items():
        done = timing.parse(cur["done"])
        live = [x for x in by_v if x[0] <= done]
        if not live:
            continue
        _, v, rows = live[-1]
        r = rows.get(key)
        if r:
            out.append({**r, "version": v["label"], "err_now": cur["err"]})
    out.sort(key=lambda r: r["done"])
    return out


KINDS = (("claude", "jobs"), ("step", "steps"))


def summary(data: timing.Data, mx=None) -> dict:
    """{"versions": [{label, rev, date, desc, jobs, steps}], "as_made": {jobs|steps: {then, now}}},
    each score from score(). `todo timing --versions --json`."""
    mx = matrix(data) if mx is None else mx
    vs = [{k: v[k] for k in ("label", "rev", "date", "desc")}
          | {name: score([r for r in rows if r["kind"] == kind]) for kind, name in KINDS} for v, rows in mx]
    am = as_made(mx)
    made = {}
    for kind, name in KINDS:
        rows = [r for r in am if r["kind"] == kind]
        made[name] = {"then": score(rows), "now": score([{"err": r["err_now"]} for r in rows])}
    return {"versions": vs, "as_made": made}


def report(sm: dict) -> str:
    """summary() as text (todo timing --versions)."""
    lines = ["Each version of the predictor, replayed on the same finished work (typical miss as a factor,",
             "2 = off by 2x either way; within 2x = share of items predicted within a factor of 2).", ""]
    line = lambda name, s: f"    {name:6} n={s['n']:4}  miss {s['miss']:.2f}x  within 2x {s['within_2x']:.0%}"
    for v in sm["versions"]:
        lines.append(f"{v['label']}  {v['desc'][:70]}")
        lines += [line(name, v[name]) for _, name in KINDS if v[name]["n"]]
    lines += ["", "As made at the time (the version live when each item finished) vs today's predictor, same items:"]
    for _, name in KINDS:
        then, now = sm["as_made"][name]["then"], sm["as_made"][name]["now"]
        if then["n"]:
            lines.append(f"    {name:6} n={then['n']:4}  then {then['miss']:.2f}x / {then['within_2x']:.0%}"
                         f"   now {now['miss']:.2f}x / {now['within_2x']:.0%}")
    return "\n".join(lines)
