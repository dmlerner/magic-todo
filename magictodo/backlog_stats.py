"""`todo backlog compare`: the backlog's ticket runs before and after a date, side by side (todo zcm5:
backlog ticket sessions moved from Opus to Sonnet the evening of 2026-11-27; docs/quota.md "Backlog on Sonnet").

A run is one to-do task the backlog started for a ticket (tag `backlog`, title "<ticket id>: ...";
the blocked-ticket reviews are left out). Per window it counts:
  runs, tickets      backlog ticket tasks created in the window, and the distinct tickets they were for
  closed             runs that closed their ticket: the ticket is closed now and its status changed
                     between the run's start and 30 minutes after it ended
  retries            runs of a ticket that already had an earlier backlog run (any time)
  $                  the runs' Claude cost (metrics.db claude_calls, every call of the task: the run,
                     replies, send-backs), API-equivalent dollars, the same figure as `todo metrics`
  $/closed           all the window's run cost over the runs that closed their ticket
and the same split by the model each run was tagged with (no tag = default, Opus).
"""

from __future__ import annotations

import datetime as dt
from pathlib import Path

from . import metrics, pebble
from .store import Store

SWITCH = dt.date(2026, 11, 28)    # first full day of backlog_model=sonnet (landed the evening of 2026-11-27, todo zcm5)
CLOSE_SLACK = dt.timedelta(minutes=30)
REVIEW_PREFIX = "Re-check blocked tickets"


def _when(s) -> dt.datetime | None:
    if not s:
        return None
    try:
        t = dt.datetime.fromisoformat(str(s).replace("Z", "+00:00"))
    except ValueError:
        return None
    return t if t.tzinfo else t.astimezone()


def model_of(task: dict) -> str:
    m = next((g[6:] for g in task["tags"] if g.startswith("model:")), None)
    return m or "default"


def runs(store: Store) -> list[dict]:
    """Every backlog ticket run, oldest first: {task, ticket, cwd, model, created, ended}."""
    out = []
    for t in store.read().values():
        if "backlog" not in t["tags"] or t["title"].startswith(REVIEW_PREFIX) or ": " not in t["title"]:
            continue
        created = _when(t.get("created"))
        if not created or not t.get("assignee_cwd"):
            continue
        out.append({"task": t["id"], "ticket": t["title"].split(": ", 1)[0], "cwd": t["assignee_cwd"],
                    "model": model_of(t), "created": created,
                    "ended": _when(t.get("completed") or t.get("archived"))})
    return sorted(out, key=lambda r: r["created"])


def tickets(rs: list[dict], listing=None) -> dict[tuple[str, str], dict]:
    """(cwd, id) -> the ticket (one `pb list --flat --all` per project; ~1 s each). Missing: not closed."""
    listing = listing or (lambda cwd: pebble.run_pb(Path(cwd), "list", "--flat", "--all"))
    out = {}
    for cwd in sorted({r["cwd"] for r in rs}):
        try:
            got = listing(cwd) or []
        except Exception:  # noqa: BLE001 - a moved project: its runs count as not closed
            got = []
        out.update({(cwd, t["id"]): t for t in got if isinstance(t, dict) and t.get("id")})
    return out


def costs(task_ids: list[str], db: Path | None = None) -> dict[str, float]:
    if not task_ids:
        return {}
    con = metrics.connect(db)
    q = ",".join("?" * len(task_ids))
    return {t: float(c or 0) for t, c in con.execute(
        f"SELECT task, SUM(cost_usd) FROM claude_calls WHERE task IN ({q}) GROUP BY task", task_ids)}


def closed_by(r: dict, tk: dict | None) -> bool:
    if not tk or tk.get("status") != "closed":
        return False
    at = _when(tk.get("statusChangedAt") or tk.get("updatedAt"))
    if not at:
        return False
    end = (r["ended"] or dt.datetime.now(dt.timezone.utc)) + CLOSE_SLACK
    return r["created"] <= at <= end


def _sum(rs: list[dict]) -> dict:
    n, closed = len(rs), sum(1 for r in rs if r["closed"])
    cost = sum(r["cost"] for r in rs)
    return {"runs": n, "tickets": len({(r["cwd"], r["ticket"]) for r in rs}), "closed": closed,
            "close_rate": round(closed / n, 3) if n else None,
            "retries": sum(1 for r in rs if r["retry"]),
            "retry_rate": round(sum(1 for r in rs if r["retry"]) / n, 3) if n else None,
            "cost": round(cost, 2), "cost_per_run": round(cost / n, 2) if n else None,
            "cost_per_closed": round(cost / closed, 2) if closed else None}


def compare(store: Store | None = None, *, split: dt.date = SWITCH, days: int = 7, db: Path | None = None,
            listing=None, today: dt.date | None = None) -> dict:
    """{before, after} windows of `days` days each side of `split` (local dates; after stops at today),
    each with its totals and `by_model`."""
    store = store or Store()
    today = today or dt.date.today()
    rs = runs(store)
    seen: set = set()
    for r in rs:
        k = (r["cwd"], r["ticket"])
        r["retry"] = k in seen
        seen.add(k)
    lo, hi = split - dt.timedelta(days=days), split + dt.timedelta(days=days)
    pick = [r for r in rs if lo <= r["created"].astimezone().date() < hi]
    tk = tickets(pick, listing)
    cost = costs([r["task"] for r in pick], db)
    for r in pick:
        r["closed"] = closed_by(r, tk.get((r["cwd"], r["ticket"])))
        r["cost"] = cost.get(r["task"], 0.0)

    def window(a: dt.date, b: dt.date) -> dict:
        w = [r for r in pick if a <= r["created"].astimezone().date() < b]
        models = sorted({r["model"] for r in w})
        return {"from": a.isoformat(), "to": (min(b, today + dt.timedelta(days=1)) - dt.timedelta(days=1)).isoformat(),
                **_sum(w), "by_model": {m: _sum([r for r in w if r["model"] == m]) for m in models}}
    return {"split": split.isoformat(), "days": days, "before": window(lo, split), "after": window(split, hi)}


def lines(c: dict) -> list[str]:
    def row(name: str, s: dict) -> str:
        pct = lambda v: "-" if v is None else f"{v * 100:.0f}%"
        usd = lambda v: "-" if v is None else f"${v:.2f}"
        return (f"  {name:<10} runs {s['runs']:>4}  tickets {s['tickets']:>4}  closed {s['closed']:>4} ({pct(s['close_rate'])})"
                f"  retries {s['retries']:>3} ({pct(s['retry_rate'])})  ${s['cost']:>8.2f}  /run {usd(s['cost_per_run'])}"
                f"  /closed {usd(s['cost_per_closed'])}")
    out = [f"backlog ticket runs, {c['days']} days each side of {c['split']} (todo zcm5; reviews left out)"]
    for name in ("before", "after"):
        w = c[name]
        out.append(f"{name} ({w['from']} to {w['to']}):")
        out.append(row("all", w))
        out += [row(m, s) for m, s in w["by_model"].items()]
    return out
