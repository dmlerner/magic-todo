"""The jobs health poller (`todo-jobs poll`, systemd timer every 2 minutes; MTD-cdah40).

No AI calls. Each pass computes every job's state, checks the shared dependencies, writes
`<jobs dir>/health.json` and touches `<jobs dir>/heartbeat` (the dead-man file `~/bin/todo-jobs-alive`
watches) and then pings healthchecks.io (`ping_healthchecks`), and pushes to Alex's phone: once per job turning failing/broken/stale/tripped, once per
dependency down 10 minutes. No repeats: a push is not sent again until the job (or dependency)
has been healthy in between. A live pass then runs the managed jobs' triggers (jobtrig.poll: mail,
retries, acknowledging input) and brings the generated schedule timers in line with the registry
(jobtimer.sync); both land in health.json (`triggers`, `timers`). Follow-ups and answers are 3b's.

States, worst first (doc "Health and what Alex sees"): `retired` (not listed), `ended`, `tripped`,
`paused`, `broken` (folder or prompt file missing: shown at once), `running`, `failing` (3 bad runs
in a row, or the runner flagged it), `failed` (the newest run failed; a retry or the next cron run
is coming), `blocked` (the newest run was blocked), `waiting on Alex` (an open Ask Alex ticket in
the job's project), `stale` (no good run or check-in within `expect_every`, counted from
registration for a new job), `ok`. The `nothing scheduled` flag rides along: a managed job
with no trigger, follow-up or open Watch ticket.
"""

from __future__ import annotations

import datetime as dt
import json
import os
import re
import subprocess
import urllib.request
from pathlib import Path

from . import jobs, nl, pebble
from .model import now_stamp
from .store import Store

BAD = ("failed", "blocked")
GOOD = jobs.GOOD
FAILING_RUNS = 3
DEP_DOWN_PUSH_S = 600
GMAIL_EVERY_S = 600
CHROME_PORT = 9333
GMAIL = Path.home() / ".claude/skills/gmail/gmail"
CREDENTIALS = Path.home() / ".claude/.credentials.json"
OAUTH_TOKEN = Path.home() / ".config/claude/oauth-token"
AUTH_ERR = re.compile(r"\b401\b|authenticat|not logged in|/login|invalid (api key|token|bearer)|oauth token", re.I)
UNITS = {"m": 60, "h": 3600, "d": 86400, "w": 604800}
PUSH_STATES = ("failing", "broken", "stale", "tripped")
# What each `uses` entry depends on (the others, e.g. fax, have no check yet).
DEP_OF_USE = {"chrome9333": "chrome9333", "gmail": "gmail"}

notify = nl.notify   # tests replace this module attribute
PING_TIMEOUT_S = 5


def ping_url_file() -> Path:
    return Path(os.environ.get("MAGICTODO_HC_URL_FILE") or Path.home() / ".config/magic-todo/healthchecks-url")


def ping_healthchecks() -> str | None:
    """Dead-man ping to healthchecks.io (URL in ~/.config/magic-todo/healthchecks-url, chmod 600; no file = off).
    Never raises and never waits long: a failed ping must not fail or slow the poller. Returns an error text or None."""
    try:
        f = ping_url_file()
        url = f.read_text().strip() if f.is_file() else ""
        if not url.startswith("https://"):
            return None
        urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "magic-todo"}),
                               timeout=PING_TIMEOUT_S).read()
    except Exception as e:
        return f"{type(e).__name__}: {e}"[:200]
    return None


def jobs_dir() -> Path:
    return Path(os.environ.get("MAGICTODO_JOBS_DIR") or nl.state_dir() / "jobs")


def seconds(duration: str | None) -> float | None:
    m = re.fullmatch(r"(\d+)([mhdw])", duration or "")
    return int(m[1]) * UNITS[m[2]] if m else None


def parse(stamp: str | None) -> dt.datetime | None:
    try:
        t = dt.datetime.fromisoformat(stamp) if stamp else None
    except ValueError:
        return None
    return t.astimezone() if t and t.tzinfo is None else t


# --- dependencies ---------------------------------------------------------------------------

def check_chrome(port: int = CHROME_PORT) -> tuple[bool, str]:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/json/version", timeout=3) as r:
            return True, json.load(r).get("Browser", "up")
    except Exception as e:
        return False, f"nothing answers on :{port} ({type(e).__name__})"


def check_gmail() -> tuple[bool, str]:
    try:
        r = subprocess.run([str(GMAIL), "count", "newer_than:1d"], capture_output=True, text=True, timeout=90)
    except Exception as e:
        return False, f"gmail check failed ({type(e).__name__})"
    return r.returncode == 0, "token works" if r.returncode == 0 else (r.stderr.strip().splitlines() or ["gmail failed"])[-1][:200]


def check_claude(store: Store, now: dt.datetime) -> tuple[bool, str]:
    """Sign-in. The long-lived token (`claude setup-token`, what unattended runs use) is judged
    from the newest run that started with it: probing would cost quota. Without it, the
    interactive login's expiry in the credentials file."""
    if OAUTH_TOKEN.is_file() and OAUTH_TOKEN.stat().st_size > 10:
        with store._reader() as conn:
            row = conn.execute("SELECT status, body FROM runs WHERE started IS NOT NULL "
                               "ORDER BY started DESC, id DESC LIMIT 1").fetchone()
        if row:
            body = json.loads(row["body"])
            text = " ".join(str(body.get(k) or "") for k in ("error", "summary"))
            if row["status"] in ("failed", "blocked", "interrupted") and AUTH_ERR.search(text):
                return False, f"the newest run failed to sign in: {text[:150]}"
        return True, "long-lived token; last run did not fail to sign in"
    try:
        exp = json.loads(CREDENTIALS.read_text())["claudeAiOauth"]["expiresAt"] / 1000
    except Exception as e:
        return False, f"no oauth-token file and no readable credentials ({type(e).__name__})"
    if exp < now.timestamp():
        return False, f"the interactive sign-in expired {(now.timestamp() - exp) / 3600:.1f} h ago and there is no long-lived token"
    return True, f"interactive sign-in valid for {(exp - now.timestamp()) / 3600:.1f} h"


def dependencies(store: Store, prev: dict, now: dt.datetime, chrome_port: int = CHROME_PORT,
                 checks: dict | None = None) -> dict:
    """{name: {ok, detail, since, checked}}: chrome9333 and claude each pass, gmail every 10 minutes
    (its previous result is carried over in between). `checks` replaces the checks (tests)."""
    checks = checks or {}
    out = {}
    for name, fn in (("chrome9333", lambda: check_chrome(chrome_port)), ("claude", lambda: check_claude(store, now)),
                     ("gmail", check_gmail)):
        old = prev.get(name) or {}
        last = parse(old.get("checked"))
        if name == "gmail" and old and last and (now - last).total_seconds() < GMAIL_EVERY_S and name not in checks:
            out[name] = old
            continue
        try:
            ok, detail = checks[name]() if name in checks else fn()
        except Exception as e:   # a broken check is a down dependency, not a crashed poll
            ok, detail = False, f"check crashed: {type(e).__name__}: {e}"
        since = old.get("since") if old and old.get("ok") == ok else now_stamp(now)
        out[name] = {"ok": ok, "detail": detail, "since": since, "checked": now_stamp(now)}
    return out


# --- per job --------------------------------------------------------------------------------

def project_dir(job: dict) -> str | None:
    p = Path(job["tickets"] or job["cwd"])
    for d in (p, *p.parents):
        if (d / ".pebble").is_dir():
            return str(d)
        if d == pebble.life_root():
            break
    return None


def ticket_counts(job: dict, cache: dict) -> dict:
    """Open Ask Alex and Watch tickets of the job's project; pb is read again only when its
    .pebble files changed (`cache` is the poller's state, keyed by folder)."""
    d = project_dir(job)
    if not d:
        return {"asks": 0, "watches": 0}
    sig = pebble.signature(d)
    hit = cache.get(d)
    if hit and hit.get("sig") == sig:
        return hit["counts"]
    try:
        tickets = pebble.read_project(d)
    except Exception:
        return hit["counts"] if hit else {"asks": 0, "watches": 0}
    c = {"asks": sum(t["ask"] for t in tickets),
         "watches": sum(t["status"] == "blocked" and bool(re.match(r"\s*watch\b", t["title"], re.I)) for t in tickets)}
    cache[d] = {"sig": sig, "counts": c}
    return c


def recent_outcomes(store: Store, name: str, n: int = FAILING_RUNS) -> list[str]:
    with store._reader() as conn:
        rows = conn.execute("SELECT status FROM runs WHERE job = ? ORDER BY coalesce(started, '') DESC, id DESC LIMIT 40",
                            (name,)).fetchall()
    return [r[0] for r in rows if r[0] in GOOD + BAD + ("needs-alex",)][:n]


def due_count(store: Store, name: str) -> int:
    with store._reader() as conn:
        return conn.execute("SELECT count(*) FROM job_due WHERE job = ?", (name,)).fetchone()[0]


def job_state(store: Store, j: dict, now: dt.datetime, *, units: set[str], procs: list[dict], tickets: dict) -> dict:
    """One job's health: {name, state, why, nothing_scheduled}."""
    def out(state, why=""):
        sched = (j["kind"] == "managed" and not j["triggers"] and not due_count(store, j["name"])
                 and not tickets["watches"])
        return {"name": j["name"], "state": state, "why": why, "nothing_scheduled": sched}

    if (j["ends"] or "9999")[:10] < now.date().isoformat():
        return out("ended", f"ended {j['ends']}")
    if j["paused"]:
        by = j["paused"].get("by", "")
        return out("tripped" if by == "tripwire" else "paused", f"by {by} {j['paused'].get('time', '')}")
    if not Path(j["cwd"]).is_dir():
        return out("broken", f"folder {j['cwd']} is missing")
    if j["prompt_file"] and not Path(j["prompt_file"]).is_file():
        return out("broken", f"prompt file {j['prompt_file']} is missing")
    why = jobs.busy(store, j["name"], units=units, procs=procs)
    if why:
        return out("running", why[0])
    last_run, last_good = parse(j["last_run"]), parse(j["last_good"])
    # A check-in (or good run) after the failure clears it; in the same second only a check does (it is the one that sets last_check).
    cleared = last_good and last_run and (last_good > last_run or (last_good == last_run and j["last_check"] == j["last_good"]))
    open_failure = j["last_outcome"] in BAD and last_run and not cleared
    recent = recent_outcomes(store, j["name"])
    if j["extra"].get("failing") or (open_failure and len(recent) >= FAILING_RUNS and all(s in BAD for s in recent)):
        return out("failing", f"{FAILING_RUNS} bad runs in a row" if not j["extra"].get("failing") else "the runner flagged it")
    if open_failure:
        return out(j["last_outcome"], (j["last_summary"] or "")[:200])
    if tickets["asks"]:
        return out("waiting on Alex", f"{tickets['asks']} open Ask Alex ticket(s)")
    gap = seconds(j["expect_every"])
    if gap:
        last = max([t for t in (last_good, parse(j["created"])) if t])
        if (now - last).total_seconds() > gap:
            return out("stale", f"no good run or check-in since {last.isoformat(timespec='minutes')} (expected every {j['expect_every']})")
    return out("ok")


# --- the poll -------------------------------------------------------------------------------

def load_state(path: Path) -> dict:
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return {}


def poll(store: Store, *, now: dt.datetime | None = None, push: bool = True, persist: bool = True,
         chrome_port: int = CHROME_PORT, checks: dict | None = None, units: set[str] | None = None,
         procs: list[dict] | None = None) -> dict:
    """One pass. Returns the health record it also wrote to health.json."""
    now = now or dt.datetime.now().astimezone()
    d = jobs_dir()
    d.mkdir(parents=True, exist_ok=True)
    state = load_state(d / "poller-state.json")
    deps = dependencies(store, state.get("deps", {}), now, chrome_port, checks)
    units = jobs.active_units() if units is None else units
    procs = jobs.claude_processes() if procs is None else procs
    cache = state.setdefault("tickets", {})
    if persist:   # Pause all in force: stop whatever slipped in since the last pass (jobpause.py)
        try:
            from . import jobpause
            if jobpause.is_paused():
                jobpause.stop_running(store, units, procs)
        except Exception:
            pass
    listing = jobs.listing(store)
    states = []
    for j in listing:
        try:
            tk = ticket_counts(j, cache)
            states.append(job_state(store, j, now, units=units, procs=procs, tickets=tk))
        except Exception as e:   # one job's trouble must not hide the others
            states.append({"name": j["name"], "state": "unknown", "why": f"{type(e).__name__}: {e}", "nothing_scheduled": False})
    pushes = []
    pushed = state.setdefault("pushed", {})
    for s in states:
        if s["state"] in PUSH_STATES:
            if pushed.get(s["name"]) != s["state"]:
                pushes.append((f"Job {s['name']}: {s['state']}", s["why"], pushed, s["name"]))
                pushed[s["name"]] = s["state"]
        else:
            pushed.pop(s["name"], None)
    used = {DEP_OF_USE[u] for j in listing if not j["paused"] and not (j["ends"] and j["ends"][:10] < now.date().isoformat())
            for u in j["uses"] if u in DEP_OF_USE} | {"claude"}
    dpushed = state.setdefault("dep_pushed", {})
    for name, dep in deps.items():
        if dep["ok"]:
            dpushed.pop(name, None)
        elif name in used and name not in dpushed and (now - parse(dep["since"])).total_seconds() >= DEP_DOWN_PUSH_S:
            pushes.append((f"Dependency down: {name}", f"{dep['detail']} (since {dep['since'][:16].replace('T', ' ')})",
                           dpushed, name))
            dpushed[name] = True
    errors = []
    if push:
        for title, msg, book, key in pushes:
            err = notify(msg or title, title)
            if err:   # not delivered: forget it, so the next pass tries again
                errors.append(f"push {title!r}: {err}")
                book.pop(key, None)
    trig, timers = {}, []
    if persist:   # triggers and timers are side effects: never in a dry run
        try:
            from . import jobtrig
            trig = jobtrig.poll(store, now)
        except Exception as e:   # the health pass and its heartbeat must survive a trigger bug
            errors.append(f"triggers: {type(e).__name__}: {e}"[:300])
        from . import jobtimer
        timers = jobtimer.try_sync(store)
    health = {"time": now_stamp(now), "jobs": states, "deps": deps, "pushes": [p[0] for p in pushes],
              **({"triggers": trig} if trig else {}), **({"timers": timers} if timers else {}),
              **({"errors": errors} if errors else {})}
    if persist:   # a dry run must not look like a live poller
        state["deps"] = deps
        (d / "poller-state.json").write_text(json.dumps(state, indent=1))
        (d / "health.json").write_text(json.dumps(health, indent=1, ensure_ascii=False))
        (d / "heartbeat").touch()
        ping_healthchecks()   # last, after the heartbeat; errors are swallowed
    return health


def format_health(h: dict) -> str:
    lines = [f"as of {h['time']}"]
    for n, dep in h["deps"].items():
        lines.append(f"dep  {n:<11} {'up  ' if dep['ok'] else 'DOWN'}  {dep['detail']}")
    for s in h["jobs"]:
        lines.append(f"job  {s['name']:<22} {s['state']:<17} {s['why']}" + ("  [nothing scheduled]" if s["nothing_scheduled"] else ""))
    for n, t in (h.get("triggers") or {}).items():
        lines.append(f"trig {n:<22} {t['action']:<17} {t['why']}")
    lines += [f"timer {t}" for t in h.get("timers") or []]
    lines += [f"error {e}" for e in h.get("errors") or []]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    import argparse
    ap = argparse.ArgumentParser(prog="todo-jobs")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("poll", help="one pass")
    p.add_argument("--dry-run", action="store_true", help="print the health; no push, no heartbeat, no state, nothing fired")
    p.add_argument("jobs", nargs="*", metavar="JOB", help="with --dry-run: what would fire for these jobs (mail, schedule, follow-ups)")
    p.add_argument("--since", help="with --dry-run JOB: look at mail this far back (30d) instead of from the trigger's baseline")
    sub.add_parser("status", help="print the last pass")
    a = ap.parse_args(argv)
    if a.cmd == "poll" and (a.jobs or a.since):
        if not a.dry_run or not a.jobs:
            ap.error("JOB and --since go with --dry-run JOB ...")
        from . import jobtrig
        since = None
        if a.since:
            secs = seconds(a.since)
            if not secs:
                ap.error(f"--since {a.since!r}: a duration like 30d, 12h")
            since = dt.datetime.now().astimezone() - dt.timedelta(seconds=secs)
        try:
            print(jobtrig.dry_run(Store(), a.jobs, since))
        except jobs.TodoError as e:
            print(f"todo-jobs: {e}")
            return 1
        return 0
    if a.cmd == "status":
        try:
            print(format_health(json.loads((jobs_dir() / "health.json").read_text())))
        except (OSError, ValueError):
            print("no health.json yet: the poller has not run")
            return 1
        return 0
    h = poll(Store(), push=not a.dry_run, persist=not a.dry_run)
    if a.dry_run:
        print(format_health(h))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
