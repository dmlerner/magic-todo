"""How long tasks take: what was measured, backfilled from history, and a prediction (todo 2026-11-15).

Everything here is derived, never stored: the samples are rebuilt from the event log, the steps table
and metrics.db, so the history before this module existed counts too (docs/timing.md).

A sample is one finished piece of work, with:
  active   seconds someone was working on it (the number predictions are about)
  wall     seconds from added (a repeating chore: from the day it fell due) to done
  wait     a Claude job: seconds from added to its first start

Where `active` comes from ("how"):
  calls     a Claude job: its claude -p sessions (kinds WORK_KINDS) in metrics.db, summed
  turns     a Claude job with no metrics rows: first to last recorded step of each turn, summed
  steps     a step of a Claude job's progress bar: the job's session time between the previous tick in
            that job (or the step's creation, if later) and this step's tick. Steps ticked within
            BURST_S of each other share the time evenly (Claude often ticks two at once).
  timer     Alex pressed Start (`todo start`, the app) and later ticked it
  reported  Alex said how long it took (`todo done --took`, `todo took`, the app's "How long?")
Alex's chores without a timer or a report have no `active`: their only number is wall.

Predictions (predict): the median of the task's own past samples when it has some (a repeating
chore); else an estimate someone set (`--estimate`), corrected by how that estimator usually misses;
else the nearest finished tasks of the same kind by title words (and project); else the typical one
for its kind and project. backtest() replays history to say how good each is.
"""

from __future__ import annotations

import datetime as dt
import json
import math
import re
import sqlite3
import statistics
import threading
from collections import Counter, defaultdict
from pathlib import Path

from . import metrics, share
from .model import ancestors, is_claudes
from .ops import undone_ids
from .store import fetch_all

WORK_KINDS = ("run", "reply", "sendback")   # claude -p sessions that do the job; route/review/bill are overhead
BURST_S = 30
LIFE = str(Path.home() / "Drive/life") + "/"
K_NEAR = 8
MIN_SIM = 0.2
PROJECT_BONUS = 0.15
EST_WEIGHT = 0.8
CAL_MIN = 5   # an estimator's calibration needs this many estimate/actual pairs; until then estimates are used as given
STOP = set("""a an and are as at be by do for from get go has have how i if in into is it its make me my
of on or our out so that the then this to up use was we what when where which will with you your via
not no all any new one add set run see""".split())


# --- time helpers ------------------------------------------------------------------------------

def parse(ts: str | None) -> dt.datetime | None:
    """An ISO time from any of our sources (aware, naive local, or a bare day) as an aware datetime."""
    if not ts:
        return None
    try:
        d = dt.datetime.fromisoformat(ts)
    except ValueError:
        return None
    return d if d.tzinfo else d.astimezone()


def overlap(a: dt.datetime, b: dt.datetime, spans: list[tuple[dt.datetime, dt.datetime]]) -> float:
    """Seconds of [a, b] covered by the (sorted, possibly overlapping) spans."""
    tot, cur = 0.0, a
    for s, e in spans:
        s, e = max(s, cur), min(e, b)
        if e > s:
            tot += (e - s).total_seconds()
            cur = e
    return tot


def fmt(seconds: float | None) -> str:
    """12s, 4m, 1h 20m, 3d."""
    if seconds is None:
        return "?"
    s = max(0, round(seconds))
    if s < 60:
        return f"{s}s"
    m = round(s / 60)
    if m < 60:
        return f"{m}m"
    h, m = divmod(m, 60)
    if h < 24:
        return f"{h}h {m}m" if m and h < 10 else f"{h}h"
    return f"{round(h / 24)}d"


def parse_minutes(text) -> float | None:
    """'20m', '1h30m', '1.5h', '90' (minutes), '45s' -> minutes; '', 'none', None -> None."""
    if text is None:
        return None
    if isinstance(text, (int, float)) and not isinstance(text, bool):
        if text < 0:
            raise ValueError("a duration can't be negative")
        return float(text)
    t = str(text).strip().lower().replace(" ", "")
    if t in ("", "none", "null"):
        return None
    if re.fullmatch(r"\d+(\.\d+)?", t):
        return float(t)
    parts = re.findall(r"(\d+(?:\.\d+)?)(d|h|m|min|s)", t)
    if not parts or "".join(a + b for a, b in parts) != t:
        raise ValueError(f"not a duration: {text!r} (try 20m, 1h30m, 1.5h)")
    mult = {"d": 1440, "h": 60, "m": 1, "min": 1, "s": 1 / 60}
    return sum(float(a) * mult[b] for a, b in parts)


# --- inputs ------------------------------------------------------------------------------------

def load_calls(path: Path | None = None) -> list[dict]:
    """claude_calls rows for dispatch tasks (not job runs), oldest first. [] when metrics.db is missing."""
    p = Path(path or metrics.db_path())
    if not p.exists():
        return []
    try:
        c = sqlite3.connect(f"file:{p}?mode=ro", uri=True, timeout=5)
        c.row_factory = sqlite3.Row
        rows = fetch_all(c, "SELECT kind, task, key, started, ended, duration_ms, cost_usd, project FROM claude_calls "
                            "WHERE task IS NOT NULL AND task != '' ORDER BY started")
        c.close()
    except sqlite3.Error:
        return []
    return [dict(r) for r in rows]


def turn_spans(store, only=None) -> dict[str, list[tuple[str, str]]]:
    """{task: [(first step time, last step time) per run turn]} from the steps table (only these
    tasks' when `only` is given)."""
    out: dict[str, list[tuple[str, str]]] = defaultdict(list)
    where, args = "job IS NULL", ()
    if only is not None:
        only = sorted(only)
        if not only:
            return out
        where, args = f"task IN ({','.join('?' * len(only))}) AND job IS NULL", tuple(only)
    with store._reader() as conn:
        for r in fetch_all(conn, f"SELECT task, min(time), max(time) FROM steps WHERE {where} "
                                 "GROUP BY task, run, turn ORDER BY min(time)", args):
            out[r[0]].append((r[1], r[2]))
    return out


def live_sessions(store) -> dict[str, str]:
    """{task: start of its session running now} (a session is in metrics.db only once it ends)."""
    live = {}
    with store._reader() as conn:   # the status column, not all 5k run bodies (MTD-7r1zgu)
        rows = conn.execute("SELECT body FROM runs WHERE status IN ('running', 'finishing') "
                            "ORDER BY coalesce(started, ''), id").fetchall()
    for row in rows:
        r = json.loads(row[0])
        if r.get("task") and not r.get("job") and r.get("status") in ("running", "finishing") and r.get("starts"):
            live[r["task"]] = r["starts"][-1]
    return live


# Read-only copies kept between the server's rebuilds (MTD-7r1zgu). Nothing in this module changes a
# task or event dict, so a Data may share them with the one before it.
_shared: dict = {}


def shared_tasks(store) -> dict:
    """store.read(), reusing the dict of every task whose row has not changed since the last call:
    json.loads of all 5k rows was a third of a rebuild. With the store version unchanged (every task
    commit bumps it; the file stat guards a database made again at the same path) not even the rows
    are read again (MTD-tclcet). A fresh outer dict each call."""
    key = ("tasks", str(store.db_path))
    with store._reader() as conn:
        r = conn.execute("SELECT value FROM meta WHERE key = 'tasks_rev'").fetchone()
        st = store.db_path.stat()   # with the file: a database made again at the same path starts over
        ver = (r[0] if r else "0", st.st_ino, st.st_mtime_ns)
        last = _shared.get(("tasks_by_ver", str(store.db_path)))
        if last and last[0] == ver:
            return dict(last[1])
        rows = fetch_all(conn, "SELECT * FROM tasks ORDER BY rowid")
    strs = store._task_json(rows)
    old = _shared.get(key, {})
    objs = {s: old.get(s) or json.loads(s) for s in strs}
    _shared[key] = objs
    out = {r["id"]: objs[s] for r, s in zip(rows, strs)}
    _shared[("tasks_by_ver", str(store.db_path))] = (ver, out)
    return dict(out)


def shared_runs(store) -> dict:
    """store.runs(), parsing only the run records written since the last call (MTD-tclcet): every
    write of a run gives it a new rev (save_run, set_seen), and `seen` is read with it, since two
    writers set that column alone. A deleted run (an erased incognito chat) just drops out."""
    key = ("runs", str(store.db_path))
    old = _shared.get(key, {})
    with store._reader() as conn:
        heads = fetch_all(conn, "SELECT key, rev, seen FROM runs ORDER BY coalesce(started, ''), id")
        want = [h["key"] for h in heads if h["key"] not in old or old[h["key"]][:2] != (h["rev"], h["seen"])]
        q = "SELECT key, rev, seen, body FROM runs"
        if len(want) > 200:
            bodies = {r["key"]: r for r in fetch_all(conn, q)}
        else:
            bodies = {r["key"]: r for r in conn.execute(f"{q} WHERE key IN ({','.join('?' * len(want))})", want)}
    new, wanted = {}, set(want)
    for h in heads:
        k = h["key"]
        if k not in wanted:
            new[k] = old[k]
        elif k in bodies:   # rev and seen as read with the body (a write between the two reads: the newer)
            b = bodies[k]
            rec = json.loads(b["body"])
            rec["seen"] = b["seen"]
            new[k] = (b["rev"], b["seen"], rec)
    _shared[key] = new
    return {k: v[2] for k, v in new.items()}


def shared_spans(store) -> dict[str, list[tuple[str, str]]]:
    """turn_spans(store), re-reading only the tasks with steps written since the last call (steps
    carry the live_rev they were last written at). The full GROUP BY over 100k steps was an eighth of
    a rebuild. A task erased since (an incognito chat) may keep its spans: nothing reads spans of a
    task that is not in the store."""
    key = ("spans", str(store.db_path))
    old = _shared.get(key)
    with store._reader() as conn:
        if old is None:
            top = conn.execute("SELECT coalesce(max(rev), 0) FROM steps").fetchone()[0]
            spans = dict(turn_spans(store))
        else:
            top, spans = old
            # INDEXED BY: left alone, SQLite walks all of steps_task for the GROUP BY
            rows = conn.execute("SELECT task, max(rev), max(job IS NULL) FROM steps INDEXED BY steps_rev "
                                "WHERE rev > ? GROUP BY task", (top,)).fetchall()
            if not rows:
                return spans
            top = max(r[1] for r in rows)
            moved = {r[0] for r in rows if r[2]}
            if moved:
                spans = {k: v for k, v in spans.items() if k not in moved}
                spans.update(turn_spans(store, moved))
                spans = dict(sorted(spans.items(), key=lambda kv: kv[1][0][0]))   # turn_spans' order
    _shared[key] = (top, spans)
    return spans


def shared_events(store) -> list[dict]:
    """store.events(), parsing only the rows added since the last call. The log only grows, except
    that erasing an incognito chat deletes its rows: a count that disagrees reads it all again."""
    key = ("events", str(store.db_path))
    with store._reader() as conn:
        top, evs = _shared.get(key, (0, []))
        new = conn.execute("SELECT seq, body FROM events WHERE seq > ? ORDER BY seq", (top,)).fetchall()
        if new:
            top, evs = new[-1][0], evs + [json.loads(r[1]) for r in new]
        # Rows after `top` that land meanwhile don't count here; a deleted one does.
        if conn.execute("SELECT count(*) FROM events WHERE seq <= ?", (top,)).fetchone()[0] != len(evs):
            rows = fetch_all(conn, "SELECT seq, body FROM events ORDER BY seq")
            top, evs = (rows[-1][0] if rows else 0), [json.loads(r[1]) for r in rows]
    _shared[key] = (top, evs)
    return evs


def norm_project(p: str | None) -> str | None:
    """scratch/<task id> folders are one per job: they are all "scratch". A parallel job's share
    (<state>/shares/<key>/<tid>[/sub]) is its main copy's folder (share.main_rel)."""
    if p and p.startswith("scratch/"):
        return "scratch"
    if p and p.startswith("/"):
        return share.main_rel(p) or p
    return p


def project_of(tasks: dict, tid: str, call_projects: dict[str, str]) -> str | None:
    """Where the work happens: the folder under life/ a Claude job ran in (metrics), else the nearest
    folder set on it or an ancestor; for Alex's own tasks, its list."""
    chain = [tasks[tid], *ancestors(tasks, tid)]
    for t in chain:
        if t["id"] in call_projects:
            return norm_project(call_projects[t["id"]])
    for t in chain:
        cwd = t.get("assignee_cwd")
        if cwd:
            return norm_project(cwd[len(LIFE):].rstrip("/") if cwd.startswith(LIFE) else cwd)
    if not is_claudes(tasks, tid):
        return next((t["list"] for t in chain if t.get("list")), None)
    return None


def is_test(tasks: dict, tid: str) -> bool:
    return any(t["title"].startswith("ZZ test") or "test" in (t.get("tags") or [])
               for t in [tasks[tid], *ancestors(tasks, tid)])


def tokens(text: str) -> list[str]:
    words = re.findall(r"[a-z][a-z0-9]+", (text or "").lower())
    return [w[:-1] if w.endswith("s") and len(w) > 4 else w for w in words if w not in STOP and len(w) > 2]


# --- samples -----------------------------------------------------------------------------------

class Data:
    """Everything a prediction needs, read once: tasks, events, Claude sessions and step spans."""

    def __init__(self, tasks: dict, events: list[dict], calls: list[dict] | None = None,
                 spans: dict | None = None, now: dt.datetime | None = None, live: dict | None = None):
        self.tasks, self.events = tasks, events
        self.calls = calls or []
        self.spans = spans or {}
        self.live = live or {}   # {task: start of the session running now} (not in metrics.db until it ends)
        self.now = now or dt.datetime.now().astimezone()
        self._samples: list[dict] | None = None

    @classmethod
    def load(cls, store, metrics_path: Path | None = None) -> "Data":
        return cls(shared_tasks(store), shared_events(store), load_calls(metrics_path), shared_spans(store),
                   live=live_sessions(store))

    @classmethod
    def refreshed(cls, old: "Data", store, metrics_path: Path | None = None) -> "Data":
        """`old` brought up to now when only the clock moved (the task store's version is unchanged):
        the same tasks and events, and the same samples and predictor; fresh session times (metrics.db,
        which runs are live, the steps written since `old`). A session that
        ended since adds its sample at the next store change, which its own completion makes anyway.
        The server did a full rebuild every minute before: ~1 s of CPU holding the GIL (MTD-7r1zgu)."""
        new = cls(old.tasks, old.events, load_calls(metrics_path), shared_spans(store), live=live_sessions(store))
        new._samples = old._samples
        for attr in ("_pred", "_est", "_children", "_by_task"):
            if getattr(old, attr, None) is not None:
                setattr(new, attr, getattr(old, attr))
        return new

    # Claude's session time, per task: [(start, end)] sorted.
    def activity(self) -> dict[str, list[tuple[dt.datetime, dt.datetime]]]:
        if hasattr(self, "_act"):
            return self._act
        act: dict[str, list] = defaultdict(list)
        for c in self.calls:
            if c["kind"] not in WORK_KINDS:
                continue
            s, e = parse(c["started"]), parse(c["ended"])
            if s and not e and c["duration_ms"]:
                e = s + dt.timedelta(milliseconds=c["duration_ms"])
            if s and e and e > s:
                act[c["task"]].append((s, e))
        for tid, spans in self.spans.items():
            if tid in act:
                continue   # metrics rows are exact; steps only fill in where they are missing
            for a, b in spans:
                s, e = parse(a), parse(b)
                if s and e and e > s:
                    act[tid].append((s, e))
        for tid, began in self.live.items():
            b = parse(began)
            if b and not any(e >= b for _, e in act.get(tid, [])):   # the session under way now
                act[tid].append((b, max(self.now, b)))
        for v in act.values():
            v.sort()
        self._act = dict(act)
        return self._act

    def own_dones(self) -> list[dict]:
        """Completion events that completed the task they name (not ones swept along by a parent),
        still standing (not undone or reverted), oldest first."""
        gone = undone_ids(self.events, "undo") | undone_ids(self.events, "revert")
        return [e for e in self.events if e["op"] == "done" and e["id"] not in gone and e.get("task") in self.tasks]

    def reported(self) -> dict[str, float]:
        """{done event id: seconds} from `took` events (the newest report for a completion wins)."""
        gone = undone_ids(self.events, "revert")
        out = {}
        for e in self.events:
            if e["op"] == "took" and e["id"] not in gone and e.get("for_event"):
                out[e["for_event"]] = e.get("took_s")
        return out

    def estimates(self) -> dict[str, tuple[float, str]]:
        """{task: (minutes, source of the edit that set it)} for the estimate standing now (read once)."""
        if hasattr(self, "_est"):
            return self._est
        out: dict[str, tuple[float, str]] = {}
        self._est = out
        for e in self.events:
            for tid, ch in (e.get("changes") or {}).items():
                if "estimate" in ch:
                    v = ch["estimate"][1]
                    if v is None:
                        out.pop(tid, None)
                    else:
                        out[tid] = (v, e["source"])
            if e["op"] == "add" and (e.get("snapshot") or {}).get("estimate") is not None:
                out[e["task"]] = (e["snapshot"]["estimate"], e["source"])
        return out

    def call_projects(self) -> dict[str, str]:
        """{task: the folder under life/ its Claude sessions ran in} (metrics.db's billed project).
        Built once per Data: every prediction asks (MTD-pw99pi: 370 rebuilds were 0.7 s)."""
        if getattr(self, "_call_projects", None) is None:
            out: dict[str, str] = {}
            for c in self.calls:
                if c.get("project"):
                    out.setdefault(c["task"], c["project"])
            self._call_projects = out
        return self._call_projects

    def children(self, tid: str) -> list[dict]:
        """The tasks whose parent is tid, in store order (one index per Data, not a scan per call)."""
        if getattr(self, "_children", None) is None:
            kids: dict[str, list[dict]] = defaultdict(list)
            for t in self.tasks.values():
                if t["parent"]:
                    kids[t["parent"]].append(t)
            self._children = kids
        return self._children.get(tid, [])

    def samples(self) -> list[dict]:
        if self._samples is None:
            self._samples = self._build()
        return self._samples

    def history(self, tid: str) -> list[dict]:
        """tid's samples, oldest first (one index per Data: a task page scanned all 5k, MTD-7r1zgu)."""
        if getattr(self, "_by_task", None) is None:
            by: dict[str, list[dict]] = defaultdict(list)
            for s in self.samples():
                by[s["task"]].append(s)
            self._by_task = by
        return self._by_task.get(tid, [])

    def runner_of(self, tid: str, act: dict) -> str | None:
        """The nearest ancestor-or-self that ran as a Claude job (has session time)."""
        for t in [self.tasks[tid], *ancestors(self.tasks, tid)]:
            if t["id"] in act:
                return t["id"]
        return None

    def _build(self) -> list[dict]:
        tasks, act = self.tasks, self.activity()
        call_projects = self.call_projects()
        costs: Counter = Counter()
        for c in self.calls:
            costs[c["task"]] += c.get("cost_usd") or 0
        ests = self.estimates()
        reported = self.reported()
        out: list[dict] = []

        projects: dict[str, str | None] = {}   # a repeating chore has many samples, one project

        def base(tid, kind, how, active, wall, done):
            t = tasks[tid]
            est = ests.get(tid)
            parent = tasks.get(t["parent"]) if t["parent"] else None
            if tid not in projects:
                projects[tid] = project_of(tasks, tid, call_projects)
            return {"task": tid, "title": t["title"], "parent_title": parent["title"] if parent else None,
                    "kind": kind, "how": how, "active_s": active, "wall_s": wall, "wait_s": None,
                    "done": done.isoformat(timespec="seconds"), "project": projects[tid],
                    "estimate_min": est[0] if est else None, "estimate_by": est[1] if est else None,
                    "cost_usd": round(costs[tid], 4) if costs.get(tid) else None, "repeat": bool(t["repeat"])}

        dones = self.own_dones()
        call_tasks = {c["task"] for c in self.calls}
        # Claude jobs: one sample per job, at its (last) completion.
        last_done: dict[str, dict] = {}
        for e in dones:
            last_done[e["task"]] = e
        for tid, spans in act.items():
            if tid not in tasks or tid not in last_done:
                continue
            e = last_done[tid]
            t, done = tasks[tid], parse(e["time"])
            active = sum((b - a).total_seconds() for a, b in spans)
            how = "calls" if tid in call_tasks else "turns"
            created = parse(t["created"])
            s = base(tid, "claude", how, active, (done - created).total_seconds() if created else None, done)
            s["wait_s"] = max(0.0, (spans[0][0] - created).total_seconds()) if created else None
            out.append(s)

        # Steps of a Claude job's progress bar, in each job's tick order.
        ticks: dict[str, list[dict]] = defaultdict(list)
        for e in dones:
            tid = e["task"]
            if tid in act or not is_claudes(tasks, tid):
                continue
            owner = self.runner_of(tid, act)
            if owner:
                ticks[owner].append(e)
        for owner, evs in ticks.items():
            spans = act[owner]
            prev = parse(tasks[owner]["created"]) or spans[0][0]
            i = 0
            while i < len(evs):
                j = i
                while j + 1 < len(evs) and (parse(evs[j + 1]["time"]) - parse(evs[j]["time"])).total_seconds() <= BURST_S:
                    j += 1
                burst = evs[i:j + 1]
                end = parse(burst[-1]["time"])
                starts = [max(prev, parse(tasks[e["task"]]["created"]) or prev) for e in burst]
                start = min(starts)
                share = overlap(start, end, spans) / len(burst)
                for e in burst:
                    created = parse(tasks[e["task"]]["created"])
                    out.append(base(e["task"], "step", "steps", share,
                                    (end - created).total_seconds() if created else None, end))
                prev = end
                i = j + 1

        # Alex's own tasks: every completion; active only when timed or reported.
        prev_done: dict[str, dt.datetime] = {}
        for e in dones:
            tid = e["task"]
            if is_claudes(tasks, tid):
                continue
            t, done = tasks[tid], parse(e["time"])
            took = reported.get(e["id"], e.get("took_s"))
            how = "reported" if e["id"] in reported else ("timer" if e.get("timer") else "reported")
            if t["repeat"]:
                old_due = ((e.get("changes") or {}).get(tid, {}).get("due") or [None])[0]
                was_due = parse((old_due or "")[:10]) or prev_done.get(tid)
                wall = (done - was_due).total_seconds() if was_due else None
            else:
                created = parse(t["created"])
                wall = (done - created).total_seconds() if created else None
            prev_done[tid] = done
            out.append(base(tid, "alex", how if took is not None else "none", took, wall, done))
        # Test tasks (`ZZ test ...`, runs in /tmp) measure the test rig, not work.
        out = [x for x in out if not is_test(tasks, x["task"]) and not (x["project"] or "").startswith("/tmp")]
        out.sort(key=lambda s: s["done"])
        return out


# --- prediction --------------------------------------------------------------------------------

def kind_of(tasks: dict, tid: str, act: dict) -> str:
    if tid in act or (tasks[tid]["assignee"] == "claude" and not any(a["id"] in act for a in ancestors(tasks, tid))):
        return "claude"
    return "step" if is_claudes(tasks, tid) else "alex"


def wquantile(vals: list[tuple[float, float]], q: float) -> float:
    """Weighted quantile of (value, weight) pairs, in log space (durations are skewed)."""
    vals = sorted((math.log(max(v, 1.0)), w) for v, w in vals)
    tot = sum(w for _, w in vals)
    acc = 0.0
    for v, w in vals:
        acc += w
        if acc >= q * tot:
            return math.exp(v)
    return math.exp(vals[-1][0])


class Predictor:
    """Predicts active seconds (and, for Claude jobs, wall seconds) from a pool of samples."""

    def __init__(self, pool: list[dict]):
        self.pool = [s for s in pool if s["active_s"] is not None and s["active_s"] > 0]
        self.by_task: dict[str, list[dict]] = defaultdict(list)
        df: Counter = Counter()
        self.vecs = []
        for s in self.pool:
            self.by_task[s["task"]].append(s)
            toks = set(tokens(s["title"]) + [f"^{w}" for w in tokens(s["parent_title"] or "")])
            df.update(toks)
            self.vecs.append(toks)
        n = max(len(self.pool), 1)
        self.idf = {w: math.log(1 + n / c) for w, c in df.items()}
        # (estimator, kind) and (estimator, doer) -> [(log estimate min, log actual min)], oldest first
        self.pairs: dict[tuple, list[tuple[float, float]]] = defaultdict(list)
        for s in self.pool:
            if s["estimate_min"]:
                xy = (math.log(s["estimate_min"]), math.log(s["active_s"] / 60))
                self.pairs[(s["estimate_by"] or "?", s["kind"])].append(xy)
                self.pairs[(s["estimate_by"] or "?", DOER[s["kind"]])].append(xy)

    def calibrate(self, mins: float, by: str, kind: str) -> tuple[float, int]:
        """(corrected minutes, pairs used): the estimate × the median actual/estimate of this estimator
        on this kind of work (until it has CAL_MIN of this one: on all the same doer's work). Per kind
        because Claude's step and job estimates miss differently. Never across doers (todo sc0k): how
        Claude's guesses of its own steps run (a fifth) says nothing about a chore of Alex's, which
        once turned a 1h dryer-vent estimate into 10m. A log-log fit (to catch that a 20m step estimate meant
        ~2m and a 1m one ~1.5m) scored worse in the backtest: docs/timing-audit-2026-11-16.md."""
        key = (by, kind)
        pts = self.pairs.get(key, [])
        if len(pts) < CAL_MIN:
            key = (by, DOER[kind])
            pts = self.pairs.get(key, [])
        if len(pts) < CAL_MIN:
            return mins, len(pts)
        gaps = self.__dict__.setdefault("_gaps", {})   # one median per pool, not per prediction (MTD-7r1zgu)
        if key not in gaps:
            gaps[key] = statistics.median(y - x for x, y in pts)
        return mins * math.exp(gaps[key]), len(pts)

    def _vec(self, toks: set[str]) -> dict[str, float]:
        v = {w: self.idf.get(w, math.log(1 + len(self.pool))) for w in toks}
        norm = math.sqrt(sum(x * x for x in v.values())) or 1.0
        return {w: x / norm for w, x in v.items()}

    def predict(self, task: dict, kind: str, project: str | None, parent_title: str | None,
                estimate: tuple[float, str] | None = None, exclude: str | None = None) -> dict | None:
        own = [s for s in self.by_task.get(task["id"], []) if s["kind"] == kind][-5:]
        if own:
            vals = [(s["active_s"], 1.0) for s in own]
            return self._out(vals, "history", f"its last {len(own)}" if len(own) > 1 else "last time", kind)
        guess = self._from_data(task, kind, project, parent_title, exclude)
        if not estimate:
            return guess
        # An estimate, corrected by how that estimator usually runs (once it has 5 samples), and
        # blended with the data, mostly the estimate (EST_WEIGHT in log space): the 2026-11-15 test
        # (docs/timing.md, "Skill test") found that about best for estimates with and without the skill.
        mins, by = estimate
        cal, n = self.calibrate(mins, by, kind)
        est = {"active_s": cal * 60, "low_s": cal * 60 * 0.6, "high_s": cal * 60 * 1.6}
        basis = f"estimate {fmt(mins * 60)}" + (f" → {fmt(cal * 60)}, how {by}'s estimates run" if n >= CAL_MIN else f" ({by})")
        if guess is None:
            return {**est, "n": n, "how": "estimate", "basis": basis}
        blend = {k: math.exp(EST_WEIGHT * math.log(max(est[k], 1)) + (1 - EST_WEIGHT) * math.log(max(guess[k], 1)))
                 for k in ("active_s", "low_s", "high_s")}
        return {**blend, "n": guess["n"], "how": "estimate", "basis": f"{basis}, with {guess['basis']}"}

    def _from_data(self, task: dict, kind: str, project: str | None, parent_title: str | None,
                   exclude: str | None) -> dict | None:
        toks = set(tokens(task["title"]) + [f"^{w}" for w in tokens(parent_title or "")])
        q = self._vec(toks)
        scored = []
        if not hasattr(self, "_svecs"):   # the samples' vectors, normalized once (todo c9qn: 260 predictions took 15 s)
            self._svecs = [self._vec(v) for v in self.vecs]
            # (kind, word) -> [(sample, weight)]: only samples of the asked kind are ever scored, so the
            # others need no sum (MTD-7r1zgu: the sums were most of a rebuild's predictions)
            self._postings: dict[tuple[str, str], list[tuple[int, float]]] = defaultdict(list)
            for i, sv in enumerate(self._svecs):
                k = self.pool[i]["kind"]
                for w, x in sv.items():
                    self._postings[(k, w)].append((i, x))
        # Only samples sharing a word can reach MIN_SIM (the project bonus alone is below it), so sum
        # over the query's postings, in the same order as the full dot product: the same floats, without
        # touching the other thousands of samples per prediction (MTD-pw99pi).
        sims: dict[int, float] = {}
        for w, x in q.items():
            for i, y in self._postings.get((kind, w), ()):
                sims[i] = sims.get(i, 0) + x * y
        cand = range(len(self.pool)) if PROJECT_BONUS >= MIN_SIM else sorted(sims)
        for i in cand:
            s = self.pool[i]
            if s["kind"] != kind or s["task"] == (exclude or task["id"]):
                continue
            sim = sims.get(i, 0)
            if project and s["project"] == project:
                sim += PROJECT_BONUS
            if sim >= MIN_SIM:
                scored.append((sim, s))
        scored.sort(key=lambda x: -x[0])
        near = scored[:K_NEAR]
        if len(near) >= 2:
            vals = [(s["active_s"], sim) for sim, s in near]
            names = ", ".join(f"“{s['title'][:40]}” {fmt(s['active_s'])}" for _, s in near[:3])
            p = self._out(vals, "similar", f"{len(near)} similar: {names}", kind)
            p["similar"] = [{"task": s["task"], "title": s["title"], "active_s": s["active_s"],
                             "sim": round(sim, 2)} for sim, s in near]
            return p
        skip = exclude or task["id"]
        if project:   # the project, then its area (music/, devtools/: they differ 5x for Claude jobs)
            area = project.split("/")[0]
            for where, key in ((project, (kind, "p", project)), (area + "/", (kind, "a", area))):
                here = self._tail(key, 30, skip)
                if len(here) >= 3:
                    return self._out([(s["active_s"], 1) for s in here], "typical",
                                     f"typical {KIND_NAMES[kind]} in {where} ({len(here)})", kind)
        same = self._tail((kind,), 50, skip)
        if len(same) >= 3:
            return self._out([(s["active_s"], 1) for s in same], "typical",
                             f"typical {KIND_NAMES[kind]} ({len(same)})", kind)
        return None

    def _tail(self, key: tuple, n: int, skip: str) -> list[dict]:
        """The last n samples of a group (by kind; kind and project; kind and area), leaving out task
        `skip`'s, oldest first. The groups are indexed once per pool: scanning the whole pool per
        prediction was a seventh of a rebuild (MTD-7r1zgu)."""
        if getattr(self, "_groups", None) is None:
            groups: dict[tuple, list[dict]] = defaultdict(list)
            for s in self.pool:
                groups[(s["kind"],)].append(s)
                groups[(s["kind"], "p", s["project"])].append(s)
                groups[(s["kind"], "a", (s["project"] or "").split("/")[0])].append(s)
            self._groups = groups
        out = []
        for s in reversed(self._groups.get(key, ())):
            if s["task"] != skip:
                out.append(s)
                if len(out) == n:
                    break
        out.reverse()
        return out

    def _out(self, vals, how, basis, kind) -> dict:
        return {"active_s": wquantile(vals, 0.5), "low_s": wquantile(vals, 0.25), "high_s": wquantile(vals, 0.75),
                "n": len(vals), "how": how, "basis": basis}


KIND_NAMES = {"claude": "Claude job", "step": "Claude step", "alex": "task"}
DOER = {"claude": "claude", "step": "claude", "alex": "alex"}   # whose hands: calibration pools only within one


# --- what callers use --------------------------------------------------------------------------

def predictor(data: Data) -> Predictor:
    if not hasattr(data, "_pred"):
        data._pred = Predictor(data.samples())
    return data._pred


def predict_task(data: Data, tid: str) -> dict | None:
    tasks, act = data.tasks, data.activity()
    t = tasks[tid]
    kind = kind_of(tasks, tid, act)
    parent = tasks.get(t["parent"]) if t["parent"] else None
    est = data.estimates().get(tid)
    if est is None and t.get("estimate") is not None:
        est = (t["estimate"], "?")
    p = predictor(data).predict(t, kind, project_of(tasks, tid, data.call_projects()), parent["title"] if parent else None, est)
    if kind == "claude" and t["status"] == "open":
        p = by_steps(data, tid) or p
    if p is None:
        return None
    p["kind"] = kind
    return p


def by_steps(data: Data, tid: str) -> dict | None:
    """A started Claude job with 2 or more steps and some still open: its time so far plus what its
    open steps predict. From a job's start this missed by 1.8x typically (57% within 2x) where the
    title-based prediction missed by 2.2x (41%): docs/timing-audit-2026-11-16.md."""
    pr = progress(data, tid)
    if not pr or pr["steps"] < 2 or pr["left_s"] is None:
        return None
    a, left = pr["active_s"], pr["left_s"]
    return {"active_s": a + left, "low_s": a + left * 0.6, "high_s": a + left * 1.6, "n": pr["steps"], "how": "steps",
            "basis": f"{fmt(a)} so far + about {fmt(left)} for {pr['steps_open']} open of {pr['steps']} steps"}


def progress(data: Data, tid: str) -> dict | None:
    """A Claude job under way or finished: time spent so far, and what is left by its open steps."""
    act = data.activity().get(tid)
    if not act:
        return None
    tasks = data.tasks
    spent = sum((b - a).total_seconds() for a, b in act)
    steps = [s for s in data.children(tid) if not s["archived"] and s["assignee"] != "claude"]
    open_steps = [s for s in steps if s["status"] == "open"]
    left = 0.0
    for s in open_steps:
        p = predict_task(data, s["id"])
        left += p["active_s"] if p else 0
    created = parse(tasks[tid]["created"])
    return {"active_s": spent, "wait_s": max(0.0, (act[0][0] - created).total_seconds()) if created else None,
            "steps": len(steps), "steps_open": len(open_steps), "left_s": left if open_steps else None}


def task_timing(data: Data, tid: str) -> dict:
    """One task's page: its measured history, the prediction, and (a Claude job) its progress."""
    t = data.tasks[tid]
    hist = data.history(tid)
    live = t["status"] == "open" and not t["archived"]   # a finished one has its history, nothing to predict
    return {"task": tid, "estimate": t.get("estimate"), "started": t.get("started"), "history": hist[-10:],
            "prediction": predict_task(data, tid) if live else None,
            "progress": progress(data, tid) if live else None}


def estimates(data: Data, ids) -> dict[str, dict]:
    """{task id: {"active_s", "low_s", "high_s", "how", "kind"}} for the given open tasks (the app's chips)."""
    out = {}
    for tid in ids:
        p = predict_task(data, tid)
        if p:
            out[tid] = {k: (round(v) if isinstance(v, float) else v) for k, v in p.items()
                        if k in ("active_s", "low_s", "high_s", "how", "kind", "n", "basis")}
    return out


def backtest(data: Data, kinds=("claude", "step", "alex")) -> dict:
    """Replay history: predict each sample from only the samples finished before it, and score.
    err = |log2(predicted / actual)|: 1.0 means off by 2x. Returns per kind and per method."""
    rows = backtest_rows(data, kinds)
    out: dict = {}
    for key in ("kind", "how"):
        g: dict[str, list] = defaultdict(list)
        for r in rows:
            g[r[key]].append(r)
        out[key] = {k: {"n": len(v), "median_err": round(sorted(x["err"] for x in v)[len(v) // 2], 2),
                        "within_2x": round(sum(x["err"] <= 1 for x in v) / len(v), 2),
                        "in_range": round(sum(x["inside"] for x in v) / len(v), 2)}
                    for k, v in g.items()}
    out["covered"] = f"{len(rows)}/{sum(1 for s in data.samples() if s['active_s'] and s['active_s'] > 0 and s['kind'] in kinds)}"
    return out


def backtest_rows(data: Data, kinds=("claude", "step", "alex"), predictor_cls=None) -> list[dict]:
    """One row per predicted sample, oldest first: what the predictor would have said before it
    finished (predicted_s, low_s, high_s, how) beside what it took (active_s), and err.
    `predictor_cls` replays another version of Predictor (timing_versions.py)."""
    return [r for r in backtest_walk(data, backtest_samples(data, kinds), predictor_cls) if r]


def backtest_samples(data: Data, kinds=("claude", "step", "alex")) -> list[dict]:
    """The samples the backtest predicts, oldest first: measured ones of the given kinds."""
    return [s for s in data.samples() if s["active_s"] and s["active_s"] > 0 and s["kind"] in kinds]


def _refit(i: int, fitted: int) -> bool:
    """Refit before sample i (pool = the i before it) once the pool has grown 5%: O(n^2) stays small."""
    return fitted < 0 or i - fitted >= max(1, i // 20)


def backtest_walk(data: Data, samples: list[dict], predictor_cls=None, start: int = 0) -> list[dict | None]:
    """The backtest row (None when nothing was predicted) for each of samples[start:]. Row i depends
    only on samples[:i+1] (its own and earlier ones; the refit points depend only on i), so a caller
    that kept the rows of an unchanged prefix resumes at `start` (timing_versions.replay)."""
    predictor_cls = predictor_cls or Predictor
    tasks = data.tasks
    fitted = -1
    for i in range(start):   # where the refit schedule stands at `start`
        if _refit(i, fitted):
            fitted = i
    pred = predictor_cls(samples[:fitted]) if fitted >= 0 else None
    out: list[dict | None] = []
    for i in range(start, len(samples)):
        s = samples[i]
        if _refit(i, fitted):
            pred, fitted = predictor_cls(samples[:i]), i
        t = tasks[s["task"]]
        parent = tasks.get(t["parent"]) if t["parent"] else None
        est = (s["estimate_min"], s["estimate_by"]) if s["estimate_min"] else None
        p = pred.predict(t, s["kind"], s["project"], parent["title"] if parent else None, est)
        row = None
        if p:
            err = abs(math.log2(max(p["active_s"], 1) / max(s["active_s"], 1)))
            row = {"task": s["task"], "done": s["done"], "project": s["project"], "kind": s["kind"],
                   "how": p["how"], "err": err, "active_s": s["active_s"], "predicted_s": p["active_s"],
                   "low_s": p["low_s"], "high_s": p["high_s"],
                   "inside": p["low_s"] <= s["active_s"] <= p["high_s"]}
        out.append(row)
    return out


def stats(data: Data) -> dict:
    """Typical active and wall time by kind, and by project for Claude's work."""
    g: dict[tuple, list] = defaultdict(list)
    for s in data.samples():
        g[(s["kind"], None)].append(s)
        if s["kind"] != "alex":
            g[(s["kind"], s["project"])].append(s)

    def summ(v):
        act = [s["active_s"] for s in v if s["active_s"]]
        wall = [s["wall_s"] for s in v if s["wall_s"] is not None]
        med = lambda xs: sorted(xs)[len(xs) // 2] if xs else None
        return {"n": len(v), "measured": len(act), "active_median_s": med(act), "wall_median_s": med(wall)}

    return {"kinds": {k: summ(v) for (k, p), v in g.items() if p is None},
            "projects": sorted(({"kind": k, "project": p, **summ(v)} for (k, p), v in g.items()
                                if p is not None and len(v) >= 3), key=lambda r: (r["kind"], -r["n"])),
            "calibration": {f"{by} {KIND_NAMES[k] if k else '(all)'}": {
                                "n": len(r), "median_ratio": round(math.exp(statistics.median(y - x for x, y in r)), 2)}
                            for (by, k), r in sorted(predictor(data).pairs.items(), key=lambda kv: (kv[0][0], kv[0][1] or ""))}}


# --- actions and views (the shared layer: cli_timing.py and timing_api.py both call these) -------

def timer(store, source: str, name: str, on: bool):
    """Start (on) or drop (off) the timer on a task Alex is about to do. Returns (task, events)."""
    from .model import resolve
    from .ops import start, stop
    with store.transaction(source) as txn:
        tid = resolve(txn.tasks, str(name), prefer="open")["id"]
        t = start(txn, tid) if on else stop(txn, tid)
    return t, txn.events


def report_took(store, source: str, name: str, took) -> tuple[dict, list[dict]]:
    """Say how long a task's last completion took: `took` is minutes or "20m" / "1h30m"."""
    from .model import TodoError, resolve
    from .ops import took as took_op
    try:
        mins = parse_minutes(took)
    except ValueError as e:
        raise TodoError(str(e)) from None
    if mins is None:
        raise TodoError("give how long it took, like 20m")
    events = store.events()
    with store.transaction(source) as txn:
        tid = resolve(txn.tasks, str(name), prefer="done")["id"]
        t = took_op(txn, tid, events, mins * 60)
    return t, txn.events


_cache: dict = {}
# One thread builds the server's Data (and its estimates) at a time; the others wait and share it.
# Before (MTD-pw99pi) every request that saw a new version built its own copy, several seconds of
# CPU each, all at once after every write, starving the server's other requests of the GIL.
_build_lock = threading.RLock()


def cached(store, metrics_path: Path | None = None) -> Data:
    """Data for the server: rebuilt when the task store changes; when only the minute rolls over
    (a running session's time grows), refreshed from the last one (Data.refreshed, MTD-7r1zgu).
    A rebuild whose samples come out the same as before (a write that finished nothing: adds, edits)
    keeps the predictor, so open_estimates redoes only the tasks the write touched.
    metrics.db is deliberately not in the key: it is written on almost every request, and a Claude
    session's new time shows within a minute anyway."""
    import time
    key = (str(store.db_path), str(metrics_path or ""), store.version())
    minute = int(time.time() // 60)
    with _build_lock:
        if _cache.get("key") == key and _cache.get("minute") == minute:
            return _cache["data"]
        old, est = _cache.get("data"), _cache.get("est")
        est = est if est and est[0] is old else None
        if _cache.get("key") == key:
            data = Data.refreshed(old, store, metrics_path)
            prev = est or _cache.get("prev")
        else:
            data, prev = Data.load(store, metrics_path), None
            if est and (_cache.get("key") or ())[:2] == key[:2] and getattr(old, "_pred", None) is not None \
                    and data.samples() == old.samples():
                data._samples, data._pred = old._samples, old._pred
                data._by_task = getattr(old, "_by_task", None)
                prev = est
        _cache.clear()
        _cache.update(key=key, minute=minute, est=None, prev=prev, data=data)
        return data


def open_estimates(data: Data) -> dict[str, dict]:
    """Predictions for every open, unarchived task (the app's chips and the Today total).
    Computing them is the slow part (~0.4 s), so the result is kept with the Data it came from, and
    a refreshed Data redoes only the tasks whose session time moved."""
    with _build_lock:
        hit = _cache.get("est")
        if hit and hit[0] is data:
            return hit[1]
        prev = _cache.get("prev") if _cache.get("data") is data else None
        out = _moved_estimates(prev[0], prev[1], data) if prev else None
        if out is None:
            out = _open_estimates(data)
        if _cache.get("data") is data:
            _cache["est"] = (data, out)
        return out


def _open_ids(data: Data) -> list[str]:
    return [t["id"] for t in data.tasks.values() if t["status"] == "open" and not t["archived"]]


def _open_estimates(data: Data) -> dict[str, dict]:
    return estimates(data, _open_ids(data))


def _moved_estimates(old: Data, old_out: dict[str, dict], data: Data) -> dict[str, dict] | None:
    """open_estimates(data) from old's, when both share one predictor (cached: a refresh, or a
    rebuild with the same samples). predict_task(t) reads t's own task, estimate, activity and
    sessions' project, the same of its ancestors (parent title, kind_of, project_of) and of its
    descendants (its steps' predictions, by_steps). So: find the tasks where any of those differ,
    and redo them with their ancestors (old and new parents) and descendants; keep the rest.
    None when old and data don't share a predictor."""
    if getattr(old, "_pred", None) is None or getattr(data, "_pred", None) is not old._pred:
        return None
    dirty: set[str] = set()   # its prediction and its ancestors' may move
    down: set[str] = set()    # its descendants' too: a task, a session project, having activity at all
    oa, na = old.activity(), data.activity()
    for a, b, deep in ((old.tasks, data.tasks, True), (old.call_projects(), data.call_projects(), True),
                       (old.estimates(), data.estimates(), False), (oa, na, False)):
        if a is b:
            continue
        for k in a.keys() | b.keys():
            x, y = a.get(k), b.get(k)
            if x is not y and x != y:
                dirty.add(k)
                if deep or (k in oa) != (k in na):   # kind_of reads only whether ancestors have activity
                    down.add(k)
    redo = set(dirty)
    for tid in dirty:
        for tasks in (old.tasks, data.tasks):
            if tid in tasks:
                redo.update(t["id"] for t in ancestors(tasks, tid))
    todo = [t for t in down if t in data.tasks]
    while todo:   # descendants, in the new tree
        for c in data.children(todo.pop()):
            if c["id"] not in redo:
                redo.add(c["id"])
                todo.append(c["id"])
    ids = _open_ids(data)
    fresh = estimates(data, [t for t in ids if t in redo])
    return {t: fresh[t] if t in redo else old_out[t] for t in ids if (fresh if t in redo else old_out).get(t)}
