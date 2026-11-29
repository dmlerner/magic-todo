"""`GET /api/jobs`: what the app's Jobs section and Today strip show (MTD-j8xfde).

One call: every live job with its health state (the poller's `health.json`, never recomputed
here: the poller is the one place that decides), last run and summary, recent runs, usage this
week, next follow-up, and a plain line of what the job may do; the shared dependencies; the
orphans and unregistered lists (empty until MTD-1f fills them: `jobs/orphans.json` and
`jobs/unregistered.json`, lists of {name, detail}, are read when they exist); and `problems`,
the jobs the Today strip lights for (failing, broken, stale, tripped) plus any dependency down.
A job the poller has not seen yet gets the registry's coarse state; a health file older than
STALE_S is reported (`health_age_s`, `poller_stale`) so a dead poller is visible.
"""

from __future__ import annotations

import datetime as dt
import json

from fastapi import FastAPI, HTTPException

from . import jobhealth, jobpause, jobrun, jobs, pace
from .model import TodoError
from .runs import run_view
from .store import Store

STALE_S = 600            # the poller runs every 2 minutes
RECENT = 8               # runs listed per job
LIGHTS = ("failing", "broken", "stale", "tripped")


def _read_list(name: str) -> list[dict]:
    try:
        v = json.loads((jobhealth.jobs_dir() / name).read_text())
    except (OSError, ValueError):
        return []
    return [x for x in v if isinstance(x, dict)] if isinstance(v, list) else []


def naive(stamp: str | None) -> str | None:
    """A stamp as local wall-clock time without an offset: what the app's date code reads."""
    t = jobhealth.parse(stamp)
    return t.astimezone().replace(tzinfo=None).isoformat(timespec="seconds") if t else stamp


def may_do(j: dict) -> str:
    """One plain line of what the job is allowed to do."""
    bits = [f"works in {j['cwd']}"]
    if j["writes"]:
        bits.append("may also write " + ", ".join(j["writes"]))
    if j["uses"]:
        bits.append("uses " + ", ".join(j["uses"]))
    if j["sites"]:
        bits.append("may open " + ", ".join(j["sites"]))
    if j["deny"]:
        bits.append(f"denied: {j['deny']}")
    from .sandbox import why_not
    if (j.get("extra") or {}).get("sandbox") == "on":
        why = why_not(j)
        bits.append(f"unsandboxed ({why})" if why else "sandboxed")
    elif (j.get("extra") or {}).get("sandbox_exception"):
        bits.append(f"not sandboxed, by design ({j['extra']['sandbox_exception']})")
    else:
        bits.append("not sandboxed")
    bits.append(f"at most {j['max_per_day']} runs a day, {j['max_runtime']} each")
    if j["budget_usd"]:
        bits.append(f"budget ${j['budget_usd']:g}")
    return "; ".join(bits)


def build(store: Store, now: dt.datetime | None = None) -> dict:
    now = now or dt.datetime.now().astimezone()
    health = jobhealth.load_state(jobhealth.jobs_dir() / "health.json")
    by_name = {s["name"]: s for s in health.get("jobs", [])}
    htime = jobhealth.parse(health.get("time"))
    age = (now - htime).total_seconds() if htime else None
    counts, last = store.step_counts(), store.last_steps()
    runs: dict[str, list[dict]] = {}
    for k, r in store.runs().items():
        if r.get("job"):
            runs.setdefault(r["job"], []).append(run_view(k, r, counts, last.get(k)))
    week = naive((now - dt.timedelta(days=7)).isoformat())
    due: dict[str, str] = {}
    with store._reader() as conn:
        for row in conn.execute("SELECT job, min(due) FROM job_due GROUP BY job"):
            due[row[0]] = row[1]
    out = []
    for j in jobs.listing(store):
        mine = sorted(runs.get(j["name"], []), key=lambda v: naive(v["started"] or v["finished"]) or "", reverse=True)
        for v in mine:
            v["started"], v["finished"] = naive(v["started"]), naive(v["finished"])
            v["starts"] = []
        h = by_name.get(j["name"])
        state, why = (h["state"], h["why"]) if h else (jobs.state(j), "the poller has not looked at it yet")
        if any(v["status"] in jobrun.LIVE for v in mine) and state not in ("paused", "tripped", "ended"):
            state, why = "running", "a run is going"
        newest = mine[0] if mine else None
        out.append({
            "name": j["name"], "purpose": j["purpose"], "kind": j["kind"], "state": state, "why": why,
            "nothing_scheduled": bool(h and h["nothing_scheduled"]),
            "triggers": j["triggers"], "expect_every": j["expect_every"], "ends": j["ends"],
            "next_due": due.get(j["name"]), "created": naive(j["created"]),
            "last_run": (newest and (newest["started"] or newest["finished"])) or naive(j["last_run"]),
            "last_outcome": (newest and newest["status"]) or j["last_outcome"],
            "last_summary": (newest and (newest["summary"] or newest["result"] or newest["error"])) or j["last_summary"],
            "last_good": naive(j["last_good"]), "paused": j["paused"],
            "usage_week_usd": round(sum(v["cost_usd"] or 0 for v in mine if (v["started"] or v["finished"] or "") >= week), 4),
            "runs_week": sum(1 for v in mine if (v["started"] or v["finished"] or "") >= week),
            "may": may_do(j), "recent": mine[:RECENT],
        })
    deps = health.get("deps", {})
    problems = [{"kind": "job", "name": o["name"], "state": o["state"], "why": o["why"]}
                for o in out if o["state"] in LIGHTS]
    problems += [{"kind": "dependency", "name": n, "state": "down", "why": d["detail"]}
                 for n, d in deps.items() if not d["ok"]]
    if age is None or age > STALE_S:
        problems.append({"kind": "poller", "name": "poller", "state": "stale",
                         "why": "the job health poller has not run in " + (f"{int(age // 60)} minutes" if age is not None else "ever")})
    return {"time": now.isoformat(timespec="seconds"), "health_time": naive(health.get("time")), "health_age_s": age,
            "poller_stale": age is None or age > STALE_S, "paused_all": jobpause.is_paused(), "pace": pace.state(), "jobs": out, "deps": deps, "problems": problems,
            "orphans": _read_list("orphans.json"), "unregistered": _read_list("unregistered.json")}


def register(app: FastAPI, store: Store) -> None:
    @app.get("/api/jobs")
    def jobs_overview():
        """Registered jobs with state, last run, usage; dependencies; orphans; unregistered; problems."""
        return build(store)

    def _job(fn, *a):
        try:
            return fn(*a)
        except TodoError as e:
            raise HTTPException(404 if "no job" in str(e).lower() else 409, str(e)) from None

    @app.post("/api/jobs/pause-all")
    def pause_all():
        """Pause all: write jobs.paused and stop running sessions (jobpause.py). {paused, stopped}."""
        return jobpause.pause_all(store)

    @app.post("/api/jobs/resume-all")
    def resume_all():
        """Resume all: remove jobs.paused. Jobs paused one by one stay paused."""
        return jobpause.resume_all()

    @app.post("/api/jobs/{name}/pause")
    def pause_job(name: str):
        return {"jobs": _job(jobs.pause, store, name)}

    @app.post("/api/jobs/{name}/resume")
    def resume_job(name: str):
        return {"jobs": _job(jobs.resume, store, name)}

    @app.post("/api/jobs/{name}/retry")
    def retry_job(name: str):
        """Run the job now (`todo job run`; gates apply). {started, detail}."""
        return _job(jobpause.retry, store, name)
