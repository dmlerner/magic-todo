"""Projects with Claude work running or queued, and an ETA for each (todo c9qn, 2026-11-18).

One read-only view (`todo projects`, GET /api/projects, the app's Projects screen). For every Pebble
project, and every folder a Claude task runs or waits in: what runs now, what is left, and when it
should be done, as a range. Also the same for one epic or ticket (`todo projects MTD-08toew`): its
open descendants and the open tickets they wait on.

The model (docs/projects.md):
  work      each piece predicted by the timing predictor (timing.py): a running job its prediction
            minus the time it has had; a queued Claude task its prediction; a ticket the prediction
            for a Claude job titled "<id>: <title>" in that project (backlog tasks are titled so).
            Every piece has low / mid / high (the predictor's 25th, 50th, 75th percentiles).
  lanes     jobs the project runs at once (backlog.max_at_once: .todo-parallel.json, else 1).
  chain     the longest blockedBy path through the open tickets (a ticket can't start before its
            blockers end), so span = max(work / lanes, chain).
  overhead  GAP_S per job: the backlog tick (every 10 min), routing, landing.
  pace      the project's measured closes per day (last RATE_DAYS days): quota, the daily hint and the
            judge's choices show up there, so the ETA is never sooner than tickets left / that rate
            (times PACE_LIKELY for the likely time, PACE_SLOW for the slow end: eta_backtest.py).
  waiting   tickets blocked on Alex or on the world (status blocked, an open unanswered Ask Alex,
            parked: `waiting`) and every ticket behind one are counted apart and left out of the
            ETA, which then says so.
  half      a second range for half the work (half_eta, MTD-j1d1uh): "all" waits on whichever ticket
            sits for days, half of it is what the backtest can stand behind.
The result is a range ("6 h - 2 days"), never one time.
"""

from __future__ import annotations

import datetime as dt
import math
from collections import defaultdict
from pathlib import Path

from . import backlog, pebble, timing
from .model import TodoError

GAP_S = 10 * 60         # overhead per job: backlog tick wait, routing, landing
RATE_DAYS = 7           # pace window
RATE_MIN = 1            # closes in the window before the pace counts (3 until the backtest, 2026-11-19)
MIN_LEFT_S = 5 * 60     # a running job past its prediction still has at least this much
DEFAULT_EST = (20 * 60.0, 40 * 60.0, 90 * 60.0)   # a piece the predictor knows nothing about
# The pace's factors, from the backtest (eta_backtest.py, docs/projects.md "Backtest", 2026-11-19, re-run
# 2026-11-26 on the backlog worker's first week): with PACE_SLOW 1.5 the real finish fell past the slow end
# 76% of the time (65% since 11-12), at 3 68% (45%). In the backlog week, projects it works finished after a
# 1.0x likely time only 36% of the time (likely 2.4x too late); 0.5x put that at 47% and the error near 0.
PACE_LIKELY = 0.5       # the likely time is never sooner than tickets / the measured pace times this (1.0 until 11-26)
PACE_SLOW = 3.0         # nor the slow end sooner than this times it (1.5 until the backtest; 3-8 alike in the backlog week)
# A second ETA beside "all by": when half the work is done (MTD-j1d1uh). "All" waits on the one ticket
# that sits for days; half of the set scored better than 80% or than leaving sitting tickets out.
HALF = 0.5
HALF_MIN = 3            # pieces of work before the half ETA is shown (half of 1 or 2 is just "all")
LIFE = timing.LIFE


# --- reading ------------------------------------------------------------------------------------

SCRATCH = str(Path.home() / ".local/share/magic-todo/work") + "/"


def rel(path: str) -> str:
    """A folder as Alex says it: under life/ without the prefix; Claude's scratch folders are one."""
    if not path:
        return "not routed yet"
    if path.startswith(SCRATCH):
        return "scratch"
    if path.rstrip("/") + "/" == LIFE:
        return "life (top)"
    return path[len(LIFE):].rstrip("/") if path.startswith(LIFE) else path


def _counted(t: dict) -> bool:
    """Tickets that are work: not test tickets, journeys, watch-on-adb waits or epics."""
    title = t.get("title") or ""
    return not (backlog.ZZ_RE.match(title) or backlog.SKIP_RE.match(title) or t.get("type") == "epic")


def waits_itself(t: dict, i: str, answered: set[str] | frozenset = frozenset()) -> bool:
    return t["status"] == "blocked" or backlog.is_parked(t) or bool(
        pebble.ASK_RE.match(t.get("title") or "") and i not in answered)


def waiting(live: dict[str, dict], answered: set[str] | frozenset = frozenset()) -> set[str]:
    """The tickets of `live` that wait on Alex or the world, and every one behind them: set blocked,
    an open Ask Alex he hasn't answered, or parked (the ones backlog.is_ready leaves to him). Open,
    unanswered Ask Alex tickets were most of the backlog week's late "all" sets (6jfk, 2026-11-26)."""
    waits = {i for i, t in live.items() if waits_itself(t, i, answered)}
    changed = True
    while changed:
        changed = False
        for i, t in live.items():
            if i not in waits and any(b in waits for b in t.get("blocked_by") or []):
                waits.add(i)
                changed = True
    return waits


def _task_project(tasks: dict, runs: dict, tid: str) -> str | None:
    """The project folder a Claude task works in: its run's main copy (a share's root), else the
    nearest folder set on it or an ancestor, resolved to its Pebble project when it has one."""
    run = next((r for r in runs.values() if r.get("task") == tid and r.get("status") in ("running", "finishing")), None)
    cwd = (run or {}).get("root") or (run or {}).get("cwd")
    if not cwd:
        t = tasks[tid]
        while t is not None and not cwd:
            cwd = t.get("assignee_cwd")
            t = tasks.get(t["parent"]) if t.get("parent") else None
    if not cwd:
        return None
    root = pebble.project_root(cwd) if Path(cwd).exists() else None
    return str(root) if root else cwd.rstrip("/")


def _is_job(tasks: dict, t: dict) -> bool:
    """An open Claude task that is a job of its own (not a step on another job's progress bar)."""
    return (t["assignee"] == "claude" and t["status"] == "open" and not t["archived"]
            and not (t.get("title") or "").lower().startswith("zz test"))


def _hidden(t: dict, now: dt.datetime) -> bool:
    h = timing.parse(t.get("hide_until"))
    return bool(h and h > now)


def last_active(events: list[dict], running: bool, now: dt.datetime) -> str | None:
    """When the project last moved (todo 1b7r): the newest Pebble log event (create, update, comment,
    close) of its tickets, in UTC, or now when a Claude job runs there. None for a project with no log."""
    if running:
        return now.astimezone(dt.timezone.utc).isoformat(timespec="seconds")
    t = max((e["time"] for e in events), default=None)
    return t.astimezone(dt.timezone.utc).isoformat(timespec="seconds") if t else None


def closes_per_day(path: str, now: dt.datetime, events: list[dict] | None = None) -> tuple[float | None, int]:
    """(closes per day over the last RATE_DAYS, closes counted); rate None below RATE_MIN. Always over
    the whole window, even for a project younger than that: projects slow down after their first
    burst, and the backtest scored pacing over the project's age worse (docs/projects.md "Backtest")."""
    since = now - dt.timedelta(days=RATE_DAYS)
    titles, closed = {}, set()
    for e in (pebble.log_events(path) if events is None else events):
        if e["type"] in ("create", "update") and e["data"].get("title"):
            titles[e["id"]] = e["data"]["title"]
        if e["type"] == "close" and since <= e["time"] <= now:
            closed.add(e["id"])
    n = sum(1 for i in closed if not backlog.ZZ_RE.match(titles.get(i, "")))
    return (n / RATE_DAYS if n >= RATE_MIN else None), n


# --- the arithmetic -----------------------------------------------------------------------------

Est = tuple[float, float, float]   # (low, mid, high) seconds


def _pred(p: dict | None) -> Est | None:
    if not p:
        return None
    return (p["low_s"], p["active_s"], p["high_s"])


def chain_s(nodes: dict[str, Est], after: dict[str, list[str]]) -> tuple[Est, list[str]]:
    """The longest blockedBy path: (its (low, mid, high) seconds, ids from first to last), by mid.
    `after[x]` is what x waits on (only ids in `nodes` count). A cycle is cut where it closes."""
    memo: dict[str, tuple[Est, list[str]]] = {}
    visiting: set[str] = set()

    def go(x: str) -> tuple[Est, list[str]]:
        if x in memo:
            return memo[x]
        visiting.add(x)
        best: tuple[Est, list[str]] = ((0.0, 0.0, 0.0), [])
        for b in after.get(x, []):
            if b in nodes and b not in visiting:
                r = go(b)
                if r[0][1] > best[0][1]:
                    best = r
        visiting.discard(x)
        own = nodes[x]
        memo[x] = (tuple(own[i] + best[0][i] for i in range(3)), best[1] + [x])
        return memo[x]

    out: tuple[Est, list[str]] = ((0.0, 0.0, 0.0), [])
    for x in nodes:
        r = go(x)
        if r[0][1] > out[0][1]:
            out = r
    return out


def eta(work: list[Est], chain: Est, lanes: int, rate: float | None, now: dt.datetime,
        tickets: int | None = None, *, gap_s: float | None = None, slow: float | None = None,
        likely: float | None = None) -> dict | None:
    """The range: low = the work alone at its quick end; high = the slow end, and never sooner
    than the project's measured pace allows for its `tickets` (with room for a slower week).
    Queued Claude tasks are not paced: the dispatcher starts them as soon as a lane is free.
    `gap_s`, `slow` and `likely` override GAP_S, PACE_SLOW and PACE_LIKELY (eta_backtest.py sweeps them)."""
    gap_s = GAP_S if gap_s is None else gap_s
    slow = PACE_SLOW if slow is None else slow
    likely = PACE_LIKELY if likely is None else likely
    n = len(work)
    tickets = n if tickets is None else tickets
    if n == 0:
        return None
    lanes = max(1, lanes)
    tot = [sum(w[i] for w in work) for i in range(3)]
    span = [max(tot[i] / lanes, chain[i]) + gap_s * n / lanes for i in range(3)]
    low, mid, high = span
    paced = None
    if rate and tickets:
        paced = tickets / rate * 86400
        mid, high = max(mid, paced * likely), max(high, paced * slow)
    when = lambda s: (now + dt.timedelta(seconds=s)).isoformat(timespec="minutes")
    return {"low_s": low, "mid_s": mid, "high_s": high, "low": when(low), "mid": when(mid), "high": when(high),
            "work_s": tot[1], "paced_s": paced, "likely": dur(mid), "text": range_text(low, high, now, mid)}


def half_pick(est: dict[str, Est], first: set[str], frac: float = HALF) -> list[str]:
    """The pieces "half done" counts: ceil(frac * n) of them, what runs now first, then the quickest
    (by mid). Which tickets go first is unknown; the quick ones are the honest guess for the soonest."""
    k = max(1, math.ceil(len(est) * frac)) if est else 0
    return sorted(est, key=lambda i: (i not in first, est[i][1], i))[:k]


def half_eta(est: dict[str, Est], first: set[str], unpaced: set[str], after: dict[str, list[str]],
             lanes: int, rate: float | None, now: dt.datetime, frac: float = HALF, **kw) -> dict | None:
    """The ETA for half the work (eta() on half_pick's pieces, their own blockedBy chain, the tickets
    among them paced). `unpaced`: pieces the pace doesn't apply to (Claude tasks, running tickets).
    None below HALF_MIN pieces."""
    if len(est) < HALF_MIN:
        return None
    pick = half_pick(est, first, frac)
    chain, _ = chain_s({i: est[i] for i in pick}, after)
    return eta([est[i] for i in pick], chain, lanes, rate, now, sum(1 for i in pick if i not in unpaced), **kw)


def dur(s: float) -> str:
    if s < 90 * 60:
        return f"{max(10, round(s / 600) * 10)} min"
    if s < 36 * 3600:
        return f"{round(s / 3600)} h"
    return f"{round(s / 86400)} days" if s >= 1.5 * 86400 else "1 day"


def range_text(low: float, high: float, now: dt.datetime, mid: float | None = None) -> str:
    """'40 min - 3 h', '18 h - 24 days (likely 16 days, by Sat Dec 12)': rounded so it doesn't
    claim more than it knows; the likely time only when it is not one of the ends."""
    a, b = dur(low), dur(high)
    text = a if a == b else (f"{a.split()[0]} - {b}" if a.split()[1:] == b.split()[1:] else f"{a} - {b}")
    extra = [f"likely {dur(mid)}"] if mid is not None and dur(mid) not in (a, b) else []
    if high >= 20 * 3600:
        extra.append(f"by {(now + dt.timedelta(seconds=high)).strftime('%a %b %-d')}")
    return text + (f" ({', '.join(extra)})" if extra else "")


# --- one project --------------------------------------------------------------------------------

class Builder:
    def __init__(self, store, view: dict | None = None, data: timing.Data | None = None,
                 now: dt.datetime | None = None):
        self.store = store
        self.now = now or dt.datetime.now().astimezone()
        self.view = view if view is not None else backlog.read_view(cached=True)
        self.data = data or timing.Data.load(store)
        self.tasks = self.data.tasks
        self.runs = store.runs()
        self.pred = timing.predictor(self.data)
        self.state = backlog.load_state()
        self.modes = backlog.project_modes(self.view, store, self.now.astimezone(dt.timezone.utc))
        self.owned = backlog.job_projects(store)
        self.claims = {(c["path"], c["ticket"]): c for c in self.state["claims"].values()}
        self.running_ids = {r["task"] for r in self.runs.values()
                            if r.get("task") and r.get("status") in ("running", "finishing")}

    def ticket_est(self, path: str, t: dict) -> Est:
        task = {"id": f"{t['id']}@ticket", "title": f"{t['id']}: {t['title']}"}
        p = self.pred.predict(task, "claude", timing.norm_project(rel(path)), None)
        return _pred(p) or DEFAULT_EST

    def task_left(self, tid: str) -> tuple[Est, dict]:
        """A Claude task's (low, mid, high) seconds still to go, and a row for it."""
        t = self.tasks[tid]
        p = timing.predict_task(self.data, tid)
        pr = timing.progress(self.data, tid) if tid in self.running_ids else None
        spent = (pr or {}).get("active_s") or 0.0
        if tid in self.running_ids and tid in self.data.live:
            # The session under way counts from its start to now (timing's step spans stop at the last tick).
            st = timing.parse(self.data.live[tid])
            if st:
                before = sum((min(b, st) - a).total_seconds() for a, b in self.data.activity().get(tid, []) if a < st)
                spent = max(spent, before + (self.now - st).total_seconds())
        est = _pred(p) or DEFAULT_EST
        left = tuple(max(MIN_LEFT_S, e - spent) for e in est)
        steps = [s for s in self.tasks.values() if s["parent"] == tid and not s["archived"] and s["assignee"] != "claude"]
        return left, {"task": tid, "title": t["title"], "running": tid in self.running_ids, "spent_s": spent,
                      "left_s": left[1], "steps": len(steps), "steps_done": sum(s["status"] == "done" for s in steps),
                      "basis": (p or {}).get("basis")}

    def claude_tasks(self) -> dict[str, list[str]]:
        """{project folder: [open Claude job ids]}, running first. A task whose folder is unknown
        (not yet routed) is under ''. Steps of a running job are not jobs."""
        out: dict[str, list[str]] = defaultdict(list)
        for t in self.tasks.values():
            if not _is_job(self.tasks, t) or (_hidden(t, self.now) and t["id"] not in self.running_ids):
                continue
            par = self.tasks.get(t["parent"]) if t.get("parent") else None
            if par and par["assignee"] == "claude" and par["status"] == "open" and t["id"] not in self.running_ids:
                continue   # a re-check or sub-job of an open job: it is part of that job
            path = _task_project(self.tasks, self.runs, t["id"]) or ""
            out[SCRATCH if path.startswith(SCRATCH) else path].append(t["id"])
        for v in out.values():
            v.sort(key=lambda i: (i not in self.running_ids, self.tasks[i]["created"]))
        return out

    def project(self, path: str, tickets: list[dict], task_ids: list[str], *, scope: set[str] | None = None,
                name: str | None = None) -> dict:
        mode = self.modes.get(path)
        lanes = backlog.max_at_once(path) if Path(path).exists() else 1
        claimed = {c["ticket"]: c["task"] for (p, _), c in self.claims.items() if p == path}
        live = {t["id"]: t for t in tickets if _counted(t) and (scope is None or t["id"] in scope)}
        # Waiting on Alex or the world, and everything behind those.
        answered = {a["id"] for a in pebble.answered(path)} if Path(path, ".pebble").is_dir() and any(
            pebble.ASK_RE.match(t["title"]) and t["status"] == "open" for t in live.values()) else set()
        waits = waiting(live, answered)
        nodes: dict[str, Est] = {}
        after = {i: list(t.get("blocked_by") or []) for i, t in live.items()}
        work: list[Est] = []
        running, queued = [], []
        in_tasks: dict[str, Est] = {}
        for tid in task_ids:
            left, row = self.task_left(tid)
            work.append(left)
            (running if row["running"] else queued).append(row)
            in_tasks[tid] = left
        for i, t in live.items():
            if i in waits:
                continue
            if i in claimed and claimed[i] in in_tasks:
                nodes[i] = in_tasks[claimed[i]]   # in the chain as its task's time left (already in work)
                continue
            if i in claimed:
                continue   # claimed by a task outside this scope (or gone): the claim's task owns it
            e = self.ticket_est(path, t)
            nodes[i], _ = e, work.append(e)
        chain, chain_ids = chain_s(nodes, after)
        events = pebble.log_events(path) if (Path(path) / ".pebble").is_dir() else []
        rate, closed = closes_per_day(path, self.now, events) if events else (None, 0)
        worked, why = self._worked(path, mode, bool(task_ids))
        e = eta(work, chain, lanes, rate, self.now, tickets=len([i for i in nodes if i not in claimed]))
        if e:
            # Half done (MTD-j1d1uh): each piece once, a claimed ticket under its id (for the chain).
            by_task = {task: i for i, task in claimed.items() if i in nodes}
            est = {by_task.get(tid, tid): left for tid, left in in_tasks.items()}
            est.update({i: n for i, n in nodes.items() if i not in claimed})
            tasks_in = {by_task.get(tid, tid) for tid in in_tasks}
            first = {by_task.get(tid, tid) for tid in in_tasks if tid in self.running_ids}
            h = half_eta(est, first, tasks_in, after, lanes, rate, self.now)
            e["half"] = {k: h[k] for k in ("low_s", "mid_s", "high_s", "mid", "high", "likely", "text")} if h else None
        ready = [i for i in nodes if i not in claimed and not [b for b in after[i] if b in live]]
        open_left = [i for i in nodes if i not in claimed]
        return {
            "path": path, "rel": name or rel(path), "worked": worked, "why": why, "lanes": lanes,
            "running": running, "queued": queued,
            "tickets_left": len(open_left), "ready": len(ready), "chain": [{"id": i, "title": live[i]["title"]} for i in chain_ids],
            "waiting": [{"id": i, "title": live[i]["title"], "ask": bool(live[i].get("ask")),
                         "behind": not waits_itself(live[i], i, answered)} for i in sorted(waits)],
            "last_active": last_active(events, bool(running), self.now),
            "closed_7d": closed, "per_day": round(rate, 1) if rate else None,
            "eta": e if worked else None, "eta_if_worked": e if not worked else None,
        }

    def _worked(self, path: str, mode: dict | None, has_tasks: bool) -> tuple[bool, str]:
        if has_tasks:
            return True, "Claude tasks running or queued"
        if path in self.owned:
            return True, f"job {self.owned[path]} works its tickets"
        if mode and mode["on"]:
            if backlog.config()["backlog"] == "off":
                return False, "the backlog worker is off (todo settings backlog=on)"
            return True, "the backlog worker starts its ready tickets"
        return False, (mode or {}).get("why") or "no Claude work is set to start here"

    # --- the views ---------------------------------------------------------------------------

    def all(self, every: bool = False) -> dict:
        by_task = self.claude_tasks()
        rows, seen = [], set()
        for p in self.view["projects"]:
            path = p["path"]
            seen.add(path)
            r = self.project(path, p["tickets"], by_task.get(path, []))
            if every or r["running"] or r["queued"] or (r["worked"] and r["tickets_left"]):
                rows.append(r)
        for path, ids in by_task.items():
            if path in seen:
                continue
            rows.append(self.project(path, [], ids))
        rows.sort(key=lambda r: (not r["running"], not r["worked"], -(r["eta"] or r["eta_if_worked"] or {}).get("mid_s", 0)))
        return {"now": self.now.isoformat(timespec="minutes"), "projects": rows, "backlog": self.backlog_line()}

    def backlog_line(self) -> dict:
        """The backlog worker's state, from its files (backlog.status without its second task read)."""
        from . import dispatch
        cfg = dispatch.config()
        cap, why = backlog.daily_cap(backlog.config(cfg))
        today = self.now.astimezone(dt.timezone.utc).date().isoformat()
        return {"mode": backlog.config(cfg)["backlog"], "cap": cap, "cap_why": why,
                "started_today": int(self.state["launches"].get(today, 0)),
                "hold": (self.state.get("judge") or {}).get("hold")}

    def one(self, name: str) -> dict:
        """A project (folder, or a fragment of its path) or a ticket / epic id."""
        by_task = self.claude_tasks()
        for p in self.view["projects"]:
            for t in p["tickets"]:
                if t["id"].lower() == name.lower():
                    return self.epic(p, t, by_task.get(p["path"], []))
        hits = [p for p in self.view["projects"] if p["path"] == name or rel(p["path"]) == name.strip("/")]
        if not hits:
            hits = [p for p in self.view["projects"] if name.lower() in rel(p["path"]).lower()]
        if len(hits) > 1:
            exact = [p for p in hits if Path(p["path"]).name.lower() == name.lower()]
            hits = exact or hits
        if len(hits) == 1:
            p = hits[0]
            return {"now": self.now.isoformat(timespec="minutes"), "project": self.project(p["path"], p["tickets"], by_task.get(p["path"], []))}
        if len(hits) > 1:
            raise TodoError(f"{name!r} matches {len(hits)} projects: " + ", ".join(rel(p["path"]) for p in hits[:8]))
        # A ticket that is not live any more: closed, or not in a project the index reads.
        raise TodoError(f"no project or open ticket matches {name!r}")

    def epic(self, p: dict, t: dict, task_ids: list[str]) -> dict:
        """A ticket and its open descendants, and every open ticket those wait on (transitively)."""
        live = {x["id"]: x for x in p["tickets"]}
        kids = defaultdict(list)
        for x in p["tickets"]:
            if x.get("parent"):
                kids[x["parent"]].append(x["id"])
        scope, todo = set(), [t["id"]]
        while todo:
            x = todo.pop()
            if x in scope:
                continue
            scope.add(x)
            todo += kids.get(x, [])
            todo += [b for b in live.get(x, {}).get("blocked_by") or [] if b in live]
        claimed = {c["ticket"]: c["task"] for (pp, _), c in self.claims.items() if pp == p["path"]}
        mine = [i for i in task_ids if i in {claimed.get(x) for x in scope}]
        r = self.project(p["path"], p["tickets"], mine, scope=scope, name=f"{t['id']}: {t['title'][:60]}")
        r["ticket"] = t["id"]
        return {"now": self.now.isoformat(timespec="minutes"), "project": r}


def overview(store, *, view: dict | None = None, data: timing.Data | None = None, every: bool = False,
             now: dt.datetime | None = None) -> dict:
    return Builder(store, view, data, now).all(every)


def one(store, name: str, *, view: dict | None = None, data: timing.Data | None = None,
        now: dt.datetime | None = None) -> dict:
    return Builder(store, view, data, now).one(name)


# --- text ---------------------------------------------------------------------------------------

def lines(r: dict, detail: bool = False) -> list[str]:
    e = r["eta"] or r["eta_if_worked"]
    when = (e["text"] if r["eta"] else f"not worked ({r['why']}); would take {e['text']}") if e else (
        "nothing left" if not r["waiting"] else "only waits on Alex")
    left = [f"{r['tickets_left']} ticket{'s' * (r['tickets_left'] != 1)} left" if r["tickets_left"] else None,
            f"{len(r['queued'])} queued" if r["queued"] else None,
            f"{len(r['waiting'])} waiting (on Alex or a date, left out)" if r["waiting"] else None,
            f"chain of {len(r['chain'])}" if len(r["chain"]) > 1 else None,
            f"{r['per_day']}/day lately" if r.get("per_day") else None]
    if e and e.get("half"):
        when += f"; half in {e['half']['text']}"
    out = [f"{r['rel']}: ETA {when}", "  " + "; ".join(x for x in left if x) if any(left) else None]
    for j in r["running"]:
        steps = f", {j['steps_done']}/{j['steps']} steps" if j["steps"] else ""
        out.append(f"  running {j['task']} {j['title'][:70]} ({timing.fmt(j['spent_s'])} in, ~{timing.fmt(j['left_s'])} left{steps})")
    if detail:
        for j in r["queued"]:
            out.append(f"  queued  {j['task']} {j['title'][:70]} (~{timing.fmt(j['left_s'])})")
        if len(r["chain"]) > 1:
            out.append("  longest chain: " + " → ".join(c["id"] for c in r["chain"]))
        for w in r["waiting"]:
            out.append(f"  waiting {w['id']} {w['title'][:70]}" + (" (behind a wait)" if w["behind"] else ""))
        if e:
            out.append(f"  range {e['low'][:16]} .. {e['high'][:16]} (work {timing.fmt(e['work_s'])}, {r['lanes']} at once"
                       + (f", pace {timing.fmt(e['paced_s'])}" if e.get("paced_s") else "") + ")")
    return [x for x in out if x]


def register(app, store) -> None:
    """GET /api/projects[?all=1] and GET /api/projects/{name}: read-only, from the server's own
    Pebble index (no pb call in a request) and the timing data it keeps (timing.cached)."""

    def view():
        idx = getattr(app.state, "pebble", None)
        return idx.view(kick=False) if idx else None

    @app.get("/api/projects")
    def get_projects(all: int = 0):
        return overview(store, view=view(), data=timing.cached(store), every=bool(all))

    @app.get("/api/projects/{name}")
    def get_project(name: str):
        return one(store, name, view=view(), data=timing.cached(store))

    @app.get("/api/projects/{name}/state")
    def get_state(name: str):
        """The project's State doc (projstate.py; `todo state NAME`)."""
        from . import projstate
        return projstate.view(store, projstate.resolve(store, name))

    @app.post("/api/projects/{name}/state", status_code=202)
    def post_state(name: str):
        """Rewrite it: queued, and a worker started for the live store (`todo state NAME --refresh`
        does it in the foreground)."""
        from . import projstate
        root = projstate.resolve(store, name)
        item = projstate.queue(store, root, why="by hand")
        return {"queued": item["id"], "state": projstate.view(store, root)}
