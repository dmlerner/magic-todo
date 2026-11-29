"""Backtest the Projects ETA range against when the work really finished (MTD-maf55y, 2026-11-19).

`todo projects --backtest`. For every Pebble project, at moments every STEP_H hours through its log,
rebuild what the ETA saw then (projects.py's model) and compare it with what happened:

  the set     the counted tickets open at that moment (open or in_progress; not waiting on Alex or a
              date, nor behind such a wait), from the log up to then (create, update, close, reopen,
              delete). Tickets deleted later leave the set: they were never done.
  the ETA     projects.eta() on those tickets: each predicted by a timing.Predictor fitted on only the
              samples finished before the moment, the blockedBy chain as it stood, the project's lanes
              today, its pace from the closes in the RATE_DAYS before the moment.
  the truth   when the last ticket of the set left the work: closed, or parked (set blocked on Alex or
              a date, which the live ETA drops from then on, or deleted). A set with a ticket still open
              today is censored: it counts as late when its high end has already passed, and is skipped
              otherwise.

Scores: how often the truth fell inside low..high, before low, after high, and the median error of the
"likely" time (log2(mid / truth): 1.0 = off by 2x). Moments 3 h apart share tickets, so the n is not n
independent tries; projects are scored too, each once.

Two groups: `paced` moments (the project had RATE_MIN closes in the last RATE_DAYS, so the pace floor
applies) and `unpaced` ones (only the work estimate). A moment with no close in the RATE_DAYS before it
is skipped: nothing was working that project then (the live view says "not worked" for those).

`score_half` does the same for the "half done" ETA (projects.half_eta, MTD-j1d1uh): the truth is when
half the set had left. Each row keeps per ticket its leave time and how often it was passed over.

The second half (`tickets`): ticket predictions (projects.ticket_est) against what Claude jobs titled
"<ID>: <title>" (the backlog's and the ticket loop's) really took, raw and scaled by each project's
median actual / predicted learned from the earlier ones only.

Results and the choices made from them: docs/projects.md, "Backtest".
"""

from __future__ import annotations

import datetime as dt
import math
import re
import statistics
from collections import defaultdict
from pathlib import Path

from . import backlog, pebble, projects, timing

STEP_H = 3
SLOWS = (1.5, 2.0, 3.0, 4.0, 6.0)
LIKELYS = (0.5, 1.0, 1.5)
GAPS_MIN = (0, 10, 30)
RECENT = dt.datetime(2026, 11, 12, tzinfo=dt.timezone.utc)   # Claude jobs (todo-dispatch, ticket loops) work most tickets from here
BACKLOG = dt.datetime(2026, 11, 19, tzinfo=dt.timezone.utc)  # the backlog worker (on since 11-18) paces the projects it works
TICKET_RE = re.compile(r"^([A-Z][A-Z0-9]*-[a-z0-9]{4,}):\s")


# --- the log, replayed --------------------------------------------------------------------------

class Replay:
    """The log played forward: `at(t)` is {id: {title, type, status, blocked_by}} as of t (t must
    not go backwards). Tickets deleted by then are gone."""

    def __init__(self, events: list[dict]):
        self.events = sorted(events, key=lambda e: e["time"])
        self.pos = 0
        self.cur: dict[str, dict] = {}

    def at(self, t: dt.datetime) -> dict:
        cur = self.cur
        while self.pos < len(self.events) and self.events[self.pos]["time"] <= t:
            e = self.events[self.pos]
            self.pos += 1
            i, d = e["id"], e["data"]
            if e["type"] == "create":
                cur[i] = {"title": d.get("title") or "", "type": d.get("type") or "task", "status": "open", "blocked_by": [], "created": e["time"]}
            elif i not in cur:
                continue
            elif e["type"] == "update":
                if "status" in d:
                    cur[i]["status"] = d["status"]
                if "blockedBy" in d:
                    cur[i]["blocked_by"] = list(d["blockedBy"] or [])
                if d.get("title"):
                    cur[i]["title"] = d["title"]
            elif e["type"] == "close":
                cur[i]["status"] = "closed"
            elif e["type"] == "reopen":
                cur[i]["status"] = "open"
            elif e["type"] == "delete":
                del cur[i]
        return cur


def work_set(tickets: dict) -> tuple[dict, set]:
    """(the counted, not-closed tickets, the ones waiting: projects.waiting). The replay keeps no
    comments, so every open Ask Alex counts as a wait (an answered one is worked soon after anyway)."""
    live = {i: t for i, t in tickets.items() if t["status"] != "closed" and projects._counted(t)}
    return live, projects.waiting(live)


def leave_times(events: list[dict]) -> dict[str, list[dt.datetime]]:
    """{ticket: [times it left the ETA's work]}: closed, set blocked (a wait on Alex or a date: the
    live ETA drops it from then on) or deleted."""
    out: dict[str, list[dt.datetime]] = defaultdict(list)
    for e in sorted(events, key=lambda e: e["time"]):
        st = e["data"].get("status") if e["type"] == "update" else None
        if e["type"] in ("close", "delete") or st in ("closed", "blocked"):
            out[e["id"]].append(e["time"])
    return out


def passed_over(closes: list[tuple[dt.datetime, str]], ticket: str, since: dt.datetime, t: dt.datetime) -> int:
    """How many other tickets of the project closed while `ticket` sat ready (from `since` to `t`)."""
    return sum(1 for w, i in closes if since < w <= t and i != ticket)


# --- the moments --------------------------------------------------------------------------------

def moments(data: timing.Data, paths: list[str] | None = None, now: dt.datetime | None = None,
            step_h: float = STEP_H) -> list[dict]:
    """One row per (project, moment) with the ETA's inputs and the truth; `score` turns rows into
    ranges for any GAP_S / PACE_SLOW / PACE_LIKELY."""
    now = now or dt.datetime.now().astimezone()
    if paths is None:
        paths = [p["path"] for p in backlog.read_view(cached=True)["projects"]]
    samples = sorted((s for s in data.samples() if s["active_s"] and s["active_s"] > 0), key=lambda s: s["done"])
    done_at = [timing.parse(s["done"]) for s in samples]
    fits: dict[int, timing.Predictor] = {}

    def fit_before(t: dt.datetime) -> timing.Predictor:
        n = sum(1 for d in done_at if d <= t)
        key = n - n % max(1, n // 20)   # refit as the pool grows 5%, as timing.backtest_rows does
        if key not in fits:
            fits[key] = timing.Predictor(samples[:key])
        return fits[key]

    rows = []
    for path in paths:
        events = pebble.log_events(path) if (Path(path) / ".pebble").is_dir() else []
        if not events:
            continue
        play, outs = Replay(events), leave_times(events)
        lanes = backlog.max_at_once(path)
        project = timing.norm_project(projects.rel(path))
        closes = sorted((e["time"], e["id"]) for e in events if e["type"] == "close")
        ready_since: dict[str, dt.datetime] = {}
        t = min(e["time"] for e in events) + dt.timedelta(hours=step_h)
        while t < now - dt.timedelta(hours=step_h):
            live, waits = work_set(play.at(t))
            todo = {i: x for i, x in live.items() if i not in waits}
            ready_since = {i: ready_since.get(i, t) for i in todo}
            rate, closed = projects.closes_per_day(path, t, [e for e in events if e["time"] <= t])
            if todo and closed:
                pred = fit_before(t)
                nodes = {i: projects._pred(pred.predict({"id": f"{i}@ticket", "title": f"{i}: {x['title']}"},
                                                        "claude", project, None)) or projects.DEFAULT_EST
                         for i, x in todo.items()}
                after = {i: [b for b in x["blocked_by"] if b in todo] for i, x in todo.items()}
                chain, _ = projects.chain_s(nodes, after)
                left = [next((w for w in outs.get(i, []) if w > t), None) for i in todo]
                truth = None if None in left else (max(left) - t).total_seconds()
                rows.append({"path": path, "project": projects.rel(path), "at": t, "work": list(nodes.values()),
                             "ids": list(todo), "after": after,
                             "left_s": [None if w is None else (w - t).total_seconds() for w in left],
                             "passed": [passed_over(closes, i, ready_since[i], t) for i in todo],
                             "running": [x["status"] == "in_progress" for x in todo.values()],
                             "chain": chain, "lanes": lanes, "rate": rate, "closed": closed,
                             "tickets": sum(1 for x in todo.values() if x["status"] != "in_progress"),
                             "n": len(todo), "truth_s": truth,
                             "censored_s": (now - t).total_seconds() if truth is None else None})
            t += dt.timedelta(hours=step_h)
    return rows


def score(rows: list[dict], gap_s: float | None = None, slow: float | None = None,
          likely: float | None = None) -> list[dict]:
    """Each row with its range (low_s, mid_s, high_s), where the truth fell (early, inside, late) and
    whether it came after the likely time (`over`). A censored row counts as late once its high end
    has passed (dropped before that), and as over once its likely time has."""
    pairs = [(r, projects.eta(r["work"], r["chain"], r["lanes"], r["rate"], r["at"], r["tickets"],
                              gap_s=gap_s, slow=slow, likely=likely)) for r in rows]
    pairs = [(r, e) for r, e in pairs if e]
    return _place([r for r, _ in pairs], [e for _, e in pairs])


def score_half(rows: list[dict], frac: float = projects.HALF, now: dt.datetime | None = None,
               **kw) -> list[dict]:
    """Like score(), for the "half done" ETA (projects.half_eta, MTD-j1d1uh): the truth is when the
    ceil(frac * n)-th ticket of the set left (censored while fewer have)."""
    now = now or dt.datetime.now().astimezone()
    out = []
    for r in rows:
        est = dict(zip(r["ids"], r["work"]))
        first = {i for i, run in zip(r["ids"], r["running"]) if run}
        e = projects.half_eta(est, first, first, r["after"], r["lanes"], r["rate"], r["at"], frac, **kw)
        if not e:
            continue
        k = len(projects.half_pick(est, first, frac))
        lefts = sorted(x for x in r["left_s"] if x is not None)
        x = {**r, "truth_s": lefts[k - 1] if len(lefts) >= k else None,
             "censored_s": None if len(lefts) >= k else (now - r["at"]).total_seconds()}
        out += _place([x], [e])
    return out


def _place(rows: list[dict], etas: list[dict]) -> list[dict]:
    out = []
    for r, e in zip(rows, etas):
        lo, mid, hi = e["low_s"], e["mid_s"], e["high_s"]
        if r["truth_s"] is None:
            if r["censored_s"] <= hi:
                continue
            where, err, over = "late", None, True
        else:
            a = max(r["truth_s"], 60)
            where = "early" if a < lo else "late" if a > hi else "inside"
            err, over = math.log2(max(mid, 60) / a), a > mid
        out.append({**r, "low_s": lo, "mid_s": mid, "high_s": hi, "where": where, "err": err, "over": over})
    return out


def summary(scored: list[dict]) -> dict:
    """Shares early / inside / late, the likely time's error on the finishes seen (signed median of
    log2(likely / real): < 0 = too soon; and its median size), the share that finished after the
    likely time, and the range's median width (log2(high / low))."""
    if not scored:
        return {"n": 0}
    n = len(scored)
    errs = [r["err"] for r in scored if r["err"] is not None]
    width = [math.log2(max(r["high_s"], 60) / max(r["low_s"], 60)) for r in scored]
    share = lambda f: round(sum(1 for r in scored if f(r)) / n, 2)
    return {"n": n, "projects": len({r["path"] for r in scored}),
            "inside": share(lambda r: r["where"] == "inside"), "early": share(lambda r: r["where"] == "early"),
            "late": share(lambda r: r["where"] == "late"), "over_likely": share(lambda r: r["over"]),
            "mid_err": round(statistics.median(errs), 2) if errs else None,
            "mid_abs_err": round(statistics.median(abs(x) for x in errs), 2) if errs else None,
            "width": round(statistics.median(width), 2)}


GROUPS = {"all": lambda r: True, "paced": lambda r: bool(r["rate"]), "unpaced": lambda r: not r["rate"],
          "paced, recent": lambda r: bool(r["rate"]) and r["at"] >= RECENT,
          "paced, backlog": lambda r: bool(r["rate"]) and r["at"] >= BACKLOG}


def groups(scored: list[dict]) -> dict:
    return {g: summary([r for r in scored if f(r)]) for g, f in GROUPS.items()}


def per_project(scored: list[dict]) -> dict:
    """Each project's scores, so one busy project doesn't stand for all."""
    g = defaultdict(list)
    for r in scored:
        g[r["project"]].append(r)
    return {k: summary(v) for k, v in sorted(g.items())}


def sweep(rows: list[dict], slows=SLOWS, likelys=LIKELYS, gaps_min=GAPS_MIN) -> list[dict]:
    """Paced scores for every (PACE_LIKELY, PACE_SLOW) at today's GAP_S, then every GAP_S at today's
    factors (the pace knobs only move paced rows)."""
    combos = [(projects.GAP_S / 60, lk, s) for lk in likelys for s in slows]
    combos += [(g, projects.PACE_LIKELY, projects.PACE_SLOW) for g in gaps_min if g != projects.GAP_S / 60]
    out = []
    for g, lk, s in combos:
        sc = [r for r in score(rows, gap_s=g * 60, slow=s, likely=lk) if r["rate"]]
        out.append({"gap_min": g, "likely": lk, "slow": s, "paced": summary(sc),
                    "recent": summary([r for r in sc if r["at"] >= RECENT])})
    return out


# --- ticket predictions vs ticket jobs ----------------------------------------------------------

def ticket_rows(pool: list[dict]) -> list[dict]:
    """Each Claude job titled "<ID>: <title>", predicted as ticket_est would (no own history, no
    estimate) from the samples finished before it, beside what it took."""
    by_done = sorted(pool, key=lambda s: s["done"])
    jobs = [s for s in by_done if s["kind"] == "claude" and s["active_s"] and TICKET_RE.match(s["title"] or "")]
    out = []
    pred, fitted = None, -1
    for s in jobs:
        before = [x for x in by_done if x["done"] < s["done"]]
        if pred is None or len(before) - fitted >= max(1, len(before) // 20):
            pred, fitted = timing.Predictor(before), len(before)
        p = pred.predict({"id": f"{TICKET_RE.match(s['title']).group(1)}@ticket", "title": s["title"]},
                         "claude", s["project"], None, exclude=s["task"])
        if p:
            out.append({"task": s["task"], "project": s["project"], "actual_s": s["active_s"],
                        "predicted_s": p["active_s"], "low_s": p["low_s"], "high_s": p["high_s"],
                        "ratio": s["active_s"] / max(p["active_s"], 1)})
    return out


def tickets(pool: list[dict], min_n: int = 5) -> dict:
    """Ticket predictions raw, and scaled by the project's (else everyone's, from `min_n` jobs) median
    actual / predicted over the earlier ticket jobs only."""
    rows = ticket_rows(pool)

    def summ(ks: list[float]) -> dict:
        if not rows:
            return {"n": 0}
        ratios = [r["actual_s"] / (r["predicted_s"] * k) for r, k in zip(rows, ks)]
        inside = [r["low_s"] * k <= r["actual_s"] <= r["high_s"] * k for r, k in zip(rows, ks)]
        return {"n": len(rows), "median_ratio": round(statistics.median(ratios), 2),
                "within_2x": round(sum(0.5 <= x <= 2 for x in ratios) / len(rows), 2),
                "inside": round(sum(inside) / len(rows), 2)}

    ks, g = [], defaultdict(list)
    for r in rows:
        ks.append(next((statistics.median(g[key]) for key in (r["project"], None) if len(g[key]) >= min_n), 1.0))
        g[r["project"]].append(r["ratio"])
        g[None].append(r["ratio"])
    by = {k: {"n": len(v), "median_ratio": round(statistics.median(v), 2)}
          for k, v in sorted(g.items(), key=lambda kv: -len(kv[1])) if k is not None}
    return {"raw": summ([1.0] * len(rows)), "scaled": summ(ks), "by_project": by}


# --- the report ---------------------------------------------------------------------------------

def report(store, *, step_h: float = STEP_H) -> dict:
    data = timing.Data.load(store)
    rows = moments(data, step_h=step_h)
    sc = score(rows)
    return {"settings": {"gap_min": projects.GAP_S / 60, "likely": projects.PACE_LIKELY, "slow": projects.PACE_SLOW},
            "now": groups(sc), "half": groups(score_half(rows)), "per_project": per_project(sc), "sweep": sweep(rows),
            "tickets": tickets(data.samples())}


def _f(s: dict) -> str:
    if not s.get("n"):
        return "n=   0"
    return (f"n={s['n']:4} ({s['projects']:2} proj)  inside {s['inside']:4.0%}  early {s['early']:4.0%}  "
            f"late {s['late']:4.0%}  after likely {s['over_likely']:4.0%}  likely err {s['mid_err']}  "
            f"|err| {s['mid_abs_err']}  width {s['width']}")


def lines(r: dict) -> list[str]:
    st = r["settings"]
    out = [f"Projects ETA backtest at GAP_S {st['gap_min']:.0f} min, PACE_LIKELY {st['likely']}, PACE_SLOW {st['slow']}",
           "(likely err: median log2(likely / real) over the finishes seen, < 0 = too soon, 1 = 2x; width: log2(high / low);",
           f" recent: from {RECENT.date()}, backlog: from {BACKLOG.date()}; docs/projects.md 'Backtest')"]
    out += [f"  {g:14} " + _f(s) for g, s in r["now"].items()]
    out += ["", f"Half done (projects.half_eta: the first {projects.HALF:.0%} of the set to leave, MTD-j1d1uh):"]
    out += [f"  {g:14} " + _f(s) for g, s in r["half"].items()]
    out += ["", "Per project:"] + [f"  {k[-34:]:34} " + _f(v) for k, v in r["per_project"].items()]
    out += ["", "Sweep, paced moments: gap min, likely, slow | all: inside, late, after likely, likely err | recent: the same"]
    for x in r["sweep"]:
        a, b = x["paced"], x["recent"]
        out.append(f"  {x['gap_min']:3.0f} {x['likely']:4} {x['slow']:4} | " + "  |  ".join(
            f"{s['inside']:4.0%} {s['late']:4.0%} {s['over_likely']:4.0%} {s['mid_err']:5}" if s.get("n") else "-" for s in (a, b)))
    t = r["tickets"]
    out += ["", "Ticket predictions vs ticket jobs (median actual / predicted, share within 2x, share inside low..high):",
            f"  raw     {t['raw']}", f"  scaled  {t['scaled']} (by the project's earlier ratio)"]
    out += [f"  {k}: {v}" for k, v in list(t["by_project"].items())[:10]]
    return out
