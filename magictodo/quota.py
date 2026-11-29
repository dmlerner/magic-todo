"""The one owner of quota policy for everything magic-todo starts (todo cpbz): dispatched tasks,
backlog tickets, managed jobs (todo job), chats, routing and planning hops. docs/quota.md.

Every launcher asks `gate()` before it starts a Claude session, and the dispatcher's poll calls
`sweep()` every couple of minutes for the sessions already running. No limit logic lives anywhere
else; what used to be caps (the backlog's per-day and parallel numbers) are hints
the backlog's judge weighs (backlog_judge.py); pace (pace.py) is display-only (todo 9f01). `max_parallel` (sessions at once, for the machine)
and a job's own `max_per_day` (its loop guard) are not quota policy and stay where they are.

The hard rules, the only caps:

1. **Out of usage.** A run hit the plan's limit (runner.quota_block): nothing starts until that
   reset; it would only fail.
2. **Reserve.** Managed work never uses the last RESERVE_PCT (10%) of the weekly plan: that is for
   Alex's own sessions. At 90% used nothing new starts until the week resets; running sessions
   finish what they are doing. Exempt: what Alex asked for directly (a reply to a run, a chat, a
   task tagged `now`, `todo job run --now`).
3. **Runaway.** One task (a request Alex made: the root task with all its subtasks, retries,
   replies and chat turns) or one job quietly eating a lot. Picked by backtest
   (docs/quota-backtest.md): a task root at TASK_USD ($90 API-equivalent, ~5% of the week) in
   total or BURN_USD ($55) in the trailing BURN_H (3) hours; a job at JOB_USD ($36) in the trailing
   24 hours. Zero trips on the managed history; it would have caught the $120-285 photo/listing
   crawls of October. A trip pauses only that task or job (a running session is stopped, its
   session kept) and sends Alex ONE notification; he answers in the app or with `todo quota`:
   approve (another TASK_USD / JOB_USD, burn not re-checked for BURN_H) or stop. The one
   legitimate Ask Alex.

Spend is API-equivalent $ from metrics.db (claude_calls.cost_usd: each call's own cost; metrics.record_call
turns a resumed session's reported running total into its increase, MTD-k75sc1) plus the live
estimate a running session writes into its run record (`live_usd`, runner.py). $ -> % of the
weekly plan is for display only: the backtest's whole-account rate scaled to the live plan (pct_per_usd()).

State (trips and answers): ~/.local/share/magic-todo/quota.json.
"""

from __future__ import annotations

import datetime as dt
import json
import os
from pathlib import Path

RESERVE_PCT = 90.0        # managed work stops here; the rest of the week is Alex's own
TASK_USD = 90.0           # a task root's total, API-equivalent $ (~5% of a Max 20x week)
BURN_USD = 55.0           # ... or this much within BURN_H hours
BURN_H = 3.0
JOB_USD = 36.0            # a job's trailing 24 hours
PCT_PER_USD = 0.055       # %-of-week per API-equivalent $ on Max 20x (backtest; pct_per_usd scales by plan)
NOTIFY_TAG = "magictodo-quota"
UTC = dt.timezone.utc


def state_path() -> Path:
    from .nl import state_dir
    return state_dir() / "quota.json"


def load() -> dict:
    try:
        s = json.loads(state_path().read_text())
    except (OSError, ValueError):
        s = {}
    s.setdefault("trips", {})
    return s


def save(s: dict) -> None:
    p = state_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(s, indent=1, ensure_ascii=False) + "\n")
    os.replace(tmp, p)


def _now(now: dt.datetime | None) -> dt.datetime:
    return (now or dt.datetime.now(UTC)).astimezone(UTC)


# --- the week -----------------------------------------------------------------------------------

def week(us: dict | None = None) -> dict:
    """{used_pct, resets, stale} for the weekly window (usage.state). A stale reading still counts for the
    reserve: within one week the used % only grows, so an old reading is a floor."""
    if us is None:
        from . import usage
        us = usage.state()
    return {"used_pct": us.get("used_pct"), "resets": us.get("resets"), "stale": bool(us.get("stale")),
            "status": us.get("status"), "projected_pct": us.get("projected_pct")}


def reserve_hold(us: dict | None = None) -> str | None:
    w = week(us)
    used = w["used_pct"]
    if used is None or used < RESERVE_PCT:
        return None
    when = (w["resets"] or "the weekly reset").replace("T", " ")
    return (f"{used:.0f}% of the week's plan used: managed work pauses at {RESERVE_PCT:.0f}%, the rest is kept "
            f"for your own sessions (until {when})")


def managed_hold(now: dt.datetime | None = None, us: dict | None = None, runs: dict | None = None) -> str | None:
    """Why no new managed work may start at all now, or None. Out of usage, then the reserve."""
    from . import runner
    if runs is None:
        try:
            from .store import Store
            runs = Store().runs()
        except Exception:  # noqa: BLE001 - no store: no out-of-usage reading
            runs = {}
    q = runner.quota_block(runs, (now or dt.datetime.now(UTC)).astimezone())
    if q:
        return f"plan usage limit until {q}"
    return reserve_hold(us)


# --- spend --------------------------------------------------------------------------------------

def _metrics_rows(since: dt.datetime, metrics_path: Path | None = None) -> list[dict]:
    """Calls since `since` with their own cost (metrics.call_costs)."""
    from . import metrics
    try:
        return metrics.call_costs(since, metrics_path, "task, job, kind")
    except Exception:  # noqa: BLE001 - metrics are best-effort
        return []


def root_of(tasks: dict, tid: str | None) -> str | None:
    seen = set()
    while tid and tid in tasks and tasks[tid].get("parent") and tid not in seen:
        seen.add(tid)
        tid = tasks[tid]["parent"]
    return tid


def _at(stamp: str) -> dt.datetime:
    t = dt.datetime.fromisoformat(stamp)
    return (t if t.tzinfo else t.astimezone()).astimezone(UTC)


def spend(tasks: dict, now: dt.datetime | None = None, runs: dict | None = None,
          metrics_path: Path | None = None, days: float = 30) -> dict:
    """{"task": {root: {usd, burn_usd, title}}, "job": {name: {usd_24h}}}: finished calls from metrics.db
    plus the live estimate of sessions running now."""
    now = _now(now)
    burn_from = now - dt.timedelta(hours=BURN_H)
    day_from = now - dt.timedelta(hours=24)
    by_task: dict[str, dict] = {}
    by_job: dict[str, dict] = {}

    def add(task, job, usd, at):
        if usd <= 0:
            return
        if job:
            d = by_job.setdefault(job, {"usd_24h": 0.0})
            if at >= day_from:
                d["usd_24h"] += usd
            return
        root = root_of(tasks, task)
        if not root:
            return
        d = by_task.setdefault(root, {"usd": 0.0, "burn_usd": 0.0, "title": (tasks.get(root) or {}).get("title")})
        d["usd"] += usd
        if at >= burn_from:
            d["burn_usd"] += usd
    for r in _metrics_rows(now - dt.timedelta(days=days), metrics_path):
        add(r["task"], r["job"], r["usd"], _at(r["started"]))
    for r in (runs or {}).values():
        if r.get("status") in ("running", "finishing", "starting") and r.get("live_usd"):
            add(r.get("task"), r.get("job"), float(r["live_usd"]), now)
    for d in list(by_task.values()) + list(by_job.values()):
        for k in d:
            if k.endswith("usd") or k.endswith("_24h"):
                d[k] = round(d[k], 2)
    return {"task": by_task, "job": by_job}


def pct_per_usd(us: dict | None = None) -> float:
    """% of the weekly plan per API-equivalent $, for display (the rules are in $). PCT_PER_USD was measured on
    the whole account against the plan's own used % while it was Max 20x (docs/quota-backtest.md); a smaller
    plan has proportionally less, so it scales by the live plan's multiplier (usage.plan). Not the monitor's
    %-per-token app share: tokens weight cache reads like output, and that put $90 at 0.7% when the whole
    account's $ against its used % says ~5%."""
    import re
    p = (us or {}).get("plan") or {}
    m = re.search(r"(\d+)x", str(p.get("tier") or p.get("name") or ""))
    mult = int(m.group(1)) if m else (1 if p.get("name") in ("Pro", "pro") else 20)
    return PCT_PER_USD * 20 / max(mult, 1)


# --- trips and answers --------------------------------------------------------------------------

def tkey(task: str | None = None, job: str | None = None) -> str:
    return f"job:{job}" if job else f"task:{task}"


def _allow(trip: dict | None, base: float) -> float:
    return base + (trip or {}).get("approved_usd", 0.0)


def runaway(sp: dict, s: dict, now: dt.datetime) -> list[dict]:
    """The tasks and jobs over the rule now (minus what Alex approved), each {key, what, usd, why}."""
    out = []
    for root, d in sp["task"].items():
        t = s["trips"].get(tkey(task=root))
        if t and t.get("status") == "pending":
            continue
        quiet = t and t.get("burn_quiet_until") and _at(t["burn_quiet_until"]) > now
        if d["usd"] >= _allow(t, TASK_USD):
            out.append({"key": tkey(task=root), "task": root, "title": d["title"], "usd": d["usd"],
                        "why": f"${d['usd']:.0f} spent in total (over ${_allow(t, TASK_USD):.0f})"})
        elif d["burn_usd"] >= BURN_USD and not quiet:
            out.append({"key": tkey(task=root), "task": root, "title": d["title"], "usd": d["usd"],
                        "why": f"${d['burn_usd']:.0f} spent in the last {BURN_H:g} hours (over ${BURN_USD:.0f})"})
    for name, d in sp["job"].items():
        t = s["trips"].get(tkey(job=name))
        if t and t.get("status") == "pending":
            continue
        if d["usd_24h"] >= _allow(t, JOB_USD):
            out.append({"key": tkey(job=name), "job": name, "title": f"job {name}", "usd": d["usd_24h"],
                        "why": f"${d['usd_24h']:.0f} spent in the last 24 hours (over ${_allow(t, JOB_USD):.0f})"})
    return out


def held_by_trip(task: str | None = None, job: str | None = None, tasks: dict | None = None,
                 s: dict | None = None) -> str | None:
    s = s if s is not None else load()
    if job:
        t = s["trips"].get(tkey(job=job))
    else:
        t = s["trips"].get(tkey(task=root_of(tasks or {}, task) or task))
    if not t:
        return None
    if t["status"] == "pending":
        return f"paused for your approval: {t['why']} (approve or stop it in the app, or `todo quota`)"
    return None   # approved, or stopped (the task was taken back; if Alex hands it to Claude again, it re-asks)


def trip(found: dict, s: dict, now: dt.datetime, send=None) -> dict:
    """Record a trip and ask Alex once (a phone notification that opens the app's Claude view)."""
    prev = s["trips"].get(found["key"]) or {}
    rec = {**prev, **{k: v for k, v in found.items() if k != "key"}, "status": "pending",
           "asked": now.isoformat(timespec="seconds")}
    s["trips"][found["key"]] = rec
    send = send if send is not None else _notify
    try:
        err = send(f"{found['title'] or found['key']}: {found['why']}. Paused until you approve another "
                   f"${TASK_USD if 'task' in found else JOB_USD:.0f} or stop it.",
                   "Claude: approve more spend?")
        if err:
            rec["notify_error"] = str(err)[:200]
    except Exception as e:  # noqa: BLE001 - the trip stands even if the phone can't be told
        rec["notify_error"] = f"{type(e).__name__}: {e}"[:200]
    return rec


def _notify(message: str, title: str) -> str | None:
    if os.environ.get("MAGICTODO_QUOTA_NOTIFY", "1") == "0":
        return None
    from . import nl
    from .refs import url
    return nl.notify(message, title, tag=NOTIFY_TAG, url=url("view:claude"))


def answer(key: str, verdict: str, store=None, now: dt.datetime | None = None) -> dict:
    """Alex's answer to a trip: approve (raise its cap by one more step; burn not re-checked for BURN_H) or
    stop (the task is taken back from Claude, the job paused)."""
    if verdict not in ("approve", "stop"):
        raise ValueError("answer approve or stop")
    now = _now(now)
    s = load()
    t = s["trips"].get(key)
    if not t:
        from .model import TodoError
        raise TodoError(f"no quota pause {key!r} (todo quota lists them)")
    if verdict == "approve":
        step = JOB_USD if key.startswith("job:") else TASK_USD
        base = JOB_USD if key.startswith("job:") else TASK_USD
        spent = float(t.get("usd") or 0)
        # the new cap is at least one step above what it has spent now
        t["approved_usd"] = max(_allow(t, base), spent) - base + step
        t.update(status="approved", answered=now.isoformat(timespec="seconds"),
                 burn_quiet_until=(now + dt.timedelta(hours=BURN_H)).isoformat(timespec="seconds"))
        _resume(key, t, store)
    else:
        t.update(status="stopped", answered=now.isoformat(timespec="seconds"))
        _stop(key, store)
    save(s)
    return {"key": key, **t}


def _store(store):
    if store is None:
        from .store import Store
        store = Store()
    return store


def _resume(key: str, t: dict, store) -> None:
    """Approved: the job resumes (if quota paused it); the tasks the pause took back from Claude go back to it."""
    kind, _, name = key.partition(":")
    store = _store(store)
    from . import actions, jobs
    if kind == "job":
        j = next((x for x in jobs.listing(store) if x["name"] == name), None)
        if j and (j.get("paused") or {}).get("by") == "quota":
            jobs.resume(store, name)
        return
    tasks = store.read()
    for tid in t.get("paused_tasks") or [name]:
        x = tasks.get(tid)
        if x and x["status"] == "open" and not x["archived"] and x.get("assignee") != "claude":
            actions.edit(store, "claude", tid, {"assignee": "claude"})


def _stop(key: str, store) -> list[str]:
    """Pause a tripped task or job: a running session is stopped (its session kept: a reply continues it),
    the task taken back from Claude, the job paused (by quota)."""
    kind, _, name = key.partition(":")
    store = _store(store)
    from . import actions, chat, dispatch, jobs, runner
    if kind == "job":
        try:
            jobs.pause(store, name, by="quota", reason="runaway-spend pause (todo quota)")
        except Exception:  # noqa: BLE001 - a retired or renamed job: nothing to pause
            pass
        for r in store.runs().values():
            if r.get("job") == name and r.get("status") in ("running", "starting") and r.get("unit"):
                try:
                    runner.stop_unit(r["unit"])
                except Exception:  # noqa: BLE001
                    pass
        return []
    tasks = store.read()
    ids = [tid for tid in tasks if root_of(tasks, tid) == name]
    was = [tid for tid in ids if tasks[tid].get("assignee") == "claude" and tasks[tid]["status"] == "open"
           and not tasks[tid]["archived"]]
    for tid in ids:
        if any(r.get("task") == tid and r.get("status") == "running" for r in store.runs().values()):
            try:
                dispatch.stop(store, tid)
            except Exception:  # noqa: BLE001 - it finished meanwhile
                pass
    tasks = store.read()
    for tid in was:
        x = tasks.get(tid)
        if x and x.get("assignee") == "claude" and x["status"] == "open" and not chat.is_chat(x):
            actions.edit(store, "claude", tid, {"assignee": None})
    return was


# --- the launchers' questions -------------------------------------------------------------------

def gate(*, task: str | None = None, job: str | None = None, tasks: dict | None = None, exempt: bool = False,
         runs: dict | None = None, us: dict | None = None, now: dt.datetime | None = None,
         hold: str | None | bool = False) -> str | None:
    """Why this launch may not start now, or None. `exempt`: Alex asked for it directly (a reply, a chat,
    tag `now`, `job run --now`): only out-of-usage holds it. `hold`: managed_hold() already worked out
    by the caller for this poll (False = work it out here)."""
    from . import runner
    if exempt:
        q = runner.quota_block(runs or {}, (now or dt.datetime.now(UTC)).astimezone())
        return f"plan usage limit until {q}" if q else None
    h = managed_hold(now, us, runs) if hold is False else hold
    if h:
        return h
    return held_by_trip(task=task, job=job, tasks=tasks)


def sweep(store, runs: dict | None = None, now: dt.datetime | None = None, send=None,
          metrics_path: Path | None = None) -> list[dict]:
    """The running check (the dispatcher's poll, every ~2 minutes): any task or job over the runaway rule is
    paused and Alex asked once. Returns the new trips."""
    now = _now(now)
    runs = store.runs() if runs is None else runs
    tasks = store.read()
    s = load()
    found = runaway(spend(tasks, now, runs, metrics_path), s, now)
    new = []
    for f in found:
        rec = trip(f, s, now, send)
        save(s)
        try:
            rec["paused_tasks"] = _stop(f["key"], store)
        except Exception as e:  # noqa: BLE001 - recorded; the gate still holds it
            rec["stop_error"] = f"{type(e).__name__}: {e}"[:200]
        save(s)
        new.append({"key": f["key"], **rec})
    return new


# --- what Alex and the judge see ---------------------------------------------------------------

def brief(us: dict | None = None) -> dict:
    """For the backlog judge: the hard rules' state in a few fields."""
    w = week(us)
    s = load()
    return {"reserve_at_pct": RESERVE_PCT, "used_pct": w["used_pct"],
            "headroom_pct": None if w["used_pct"] is None else round(RESERVE_PCT - w["used_pct"], 1),
            "paused_for_approval": [k for k, t in s["trips"].items() if t.get("status") == "pending"]}


def status(store=None, now: dt.datetime | None = None, us: dict | None = None,
           tasks: dict | None = None, runs: dict | None = None) -> dict:
    """GET /api/quota and `todo quota`: the plan, the week, the hard rules, trips, and the biggest spenders
    measured against the runaway rule. `tasks` / `runs`: the caller's read of the store, when it has one
    (settings_view: reading all of both again was most of its CPU, MTD-7r1zgu)."""
    from . import pace, usage
    now = _now(now)
    us = us if us is not None else usage.state()
    store = _store(store)
    runs = store.runs() if runs is None else runs
    tasks = store.read() if tasks is None else tasks
    sp = spend(tasks, now, runs)
    ppu = pct_per_usd(us)
    s = load()
    top = sorted(sp["task"].items(), key=lambda x: -x[1]["usd"])[:5]
    return {
        "plan": us.get("plan"),
        "week": week(us),
        "hold": managed_hold(now, us, runs),
        "reserve_pct": RESERVE_PCT,
        "rules": {"task_usd": TASK_USD, "burn_usd": BURN_USD, "burn_h": BURN_H, "job_usd": JOB_USD,
                  "pct_per_usd": round(ppu, 4), "task_pct": round(TASK_USD * ppu, 1), "job_pct": round(JOB_USD * ppu, 1)},
        "trips": [{"key": k, **t} for k, t in sorted(s["trips"].items(), key=lambda x: x[1].get("asked") or "", reverse=True)
                  if t.get("status") == "pending" or (t.get("asked") or "") >= (now - dt.timedelta(days=7)).isoformat()],
        "top_tasks": [{"task": k, "title": d["title"], "usd": d["usd"], "burn_usd": d["burn_usd"]} for k, d in top],
        "top_jobs": sorted(({"job": k, "usd_24h": d["usd_24h"]} for k, d in sp["job"].items()), key=lambda x: -x["usd_24h"])[:5],
        "pace_hint": pace.state().get("reason"),
    }
