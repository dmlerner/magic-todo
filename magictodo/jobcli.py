"""`todo job ...`: the jobs registry from the command line (see jobs.py and
docs/claude-automations-design.md, Registry)."""

from __future__ import annotations

import argparse
import datetime as dt
import json
import sys

from . import jobs
from .model import TodoError


def _common(p: argparse.ArgumentParser) -> None:
    p.add_argument("--json", action="store_true", default=argparse.SUPPRESS, help="machine-readable output")


def _config_flags(p: argparse.ArgumentParser, adding: bool) -> None:
    clear = "" if adding else "; '' clears"
    p.add_argument("--cwd", help="the job's project folder")
    p.add_argument("--purpose", help="one sentence: what the job is for")
    p.add_argument("--prompt-file", help="the prompt a run starts with" + clear)
    p.add_argument("--model", help="model for its runs" + clear)
    p.add_argument("--uses", help="comma list of dependencies: chrome9333,gmail,fax" + clear)
    p.add_argument("--mail", help="Gmail query that triggers a run (managed jobs)" + clear)
    p.add_argument("--every", help="run on a schedule (a generated systemd timer): 30m, 2h, 1d, 1w" + clear)
    p.add_argument("--at", help="run at systemd calendar times, e.g. 'Mon,Thu 09:00' or '*-*-* 07:30'" + clear)
    p.add_argument("--command", help="external jobs: the command its timer runs (via todo-job wrap, /bin/sh, in cwd)" + clear)
    p.add_argument("--expect-every", help="stale after this long without a good run or check" + clear)
    p.add_argument("--ends", help="finished after this date (YYYY-MM-DD)" + clear)
    p.add_argument("--tickets", help="Pebble project folder for its Ask Alex tickets (default: cwd)" + clear)
    p.add_argument("--write", dest="writes", help="comma list of extra writable folders" + clear)
    p.add_argument("--site", dest="sites", help="comma list of money-site domains it may open" + clear)
    p.add_argument("--deny", help="tool deny rules" + clear)
    p.add_argument("--sandbox", choices=("on", "off"),
                   help="run its sessions in the sandbox (default off)")
    p.add_argument("--sandbox-exception", metavar="REASON",
                   help="why it stays unsandboxed by design (docs/sandbox.md 'Exceptions')" + clear)
    p.add_argument("--max-runtime", help="longest a run may take (default 2h)")
    p.add_argument("--budget-usd", help="plan-usage budget per run" + clear)
    p.add_argument("--max-per-day", help="launches per day (default 6)")
    kind = p.add_mutually_exclusive_group()
    kind.add_argument("--external", dest="kind", action="store_const", const="external",
                      help="runs its own command (from its generated timer with --command, or its own caller via todo-job wrap); magic-todo only records it")
    kind.add_argument("--managed", dest="kind", action="store_const", const="managed",
                      help="triggered by magic-todo (the default)")


def add_parser(sub) -> None:
    p = sub.add_parser("job", help="the registry of unattended Claude jobs")
    js = p.add_subparsers(dest="job_cmd", required=True, metavar="JOB_COMMAND")

    q = js.add_parser("add", help="register a job")
    q.add_argument("name")
    _config_flags(q, adding=True)
    _common(q)

    q = js.add_parser("set", help="change a job's fields")
    q.add_argument("name")
    _config_flags(q, adding=False)
    _common(q)

    q = js.add_parser("list", help="the registry, one line per job")
    q.add_argument("--all", action="store_true", help="include retired jobs")
    q.add_argument("--hidden", action="store_true", help="also the jobs hidden with `todo hide job:NAME` (marked hidden)")
    _common(q)

    from . import cli_runs
    cli_runs.add_job_parser(js)

    q = js.add_parser("show", help="one job in full, with its latest runs")
    q.add_argument("name")
    _common(q)

    q = js.add_parser("report", help="record the outcome of one run (cron scripts call this)")
    q.add_argument("name")
    q.add_argument("--outcome", required=True, choices=jobs.OUTCOMES)
    q.add_argument("--summary", default="", help="what happened, one or two sentences")
    q.add_argument("--reason", default="", help="why it ran")
    _common(q)

    q = js.add_parser("check", help="heartbeat: 'looked, nothing to do'")
    q.add_argument("name")
    _common(q)

    for name, hlp in (("pause", "stop a job from starting runs (--all: Pause all, also stops running sessions)"),
                      ("resume", "undo pause (and retire); --all removes Pause all")):
        q = js.add_parser(name, help=hlp)
        q.add_argument("name", nargs="?")
        q.add_argument("--all", action="store_true", help="Pause all / Resume all: the flag file every job and wrapped line tests")
        _common(q)

    q = js.add_parser("retry", help="run a managed job now (Retry button); the runner's gates apply")
    q.add_argument("name")
    _common(q)

    q = js.add_parser("trip", help="a guard (e.g. the gmail loop caps) pauses a job: shown as tripped")
    q.add_argument("name")
    q.add_argument("--reason", default="")
    _common(q)

    q = js.add_parser("retire", help="take a job out of the lists for good (its history stays)")
    q.add_argument("name")
    _common(q)

    q = js.add_parser("run", help="run the job once now: gates, preflight, a Claude session; "
                      "prints its final text; exit 0 done/needs-alex, 75 otherwise")
    q.add_argument("name")
    q.add_argument("--reason", default="", help="why it runs now (goes in the prompt)")
    q.add_argument("--prompt-file", help="use this prompt instead of the job's")
    q.add_argument("--model", help="use this model instead of the job's")
    q.add_argument("--now", action="store_true", help="Alex asked for this run: exempt from the 90%% weekly reserve and runaway pauses (quota.py)")

    q = js.add_parser("seen", help="the job's acknowledged input (mail ids handled by a run that exited 0)")
    q.add_argument("name")
    q.add_argument("--kind", default="mail", help="mail (default), mail-before (older than the baseline), answer (Ask Alex answers), or all")
    q.add_argument("--add", help="comma list of ids to mark handled (copying an old watcher's seen ids)")
    _common(q)

    q = js.add_parser("due", help="the job's follow-ups; with DATE TEXT add one (same text: rescheduled); it fires a run "
                      "when due, not sooner than 2 h after the last run")
    q.add_argument("name")
    q.add_argument("when", nargs="?", help="YYYY-MM-DD (09:00) or YYYY-MM-DDTHH:MM")
    q.add_argument("text", nargs="*", help="what to do then")
    q.add_argument("--replace", action="store_true", help="drop the job's other follow-ups first (as a run's DUE: lines do)")
    q.add_argument("--clear", action="store_true", help="drop all its follow-ups")
    _common(q)

    q = js.add_parser("timers", help="each scheduled job's generated systemd timer; --sync regenerates them first")
    q.add_argument("--sync", action="store_true", help="write, refresh or remove the units to match the registry")
    _common(q)

    q = js.add_parser("busy", help="exit 0 if a session of the job is running now, else 1")
    q.add_argument("name")
    _common(q)


def _fields(args) -> dict:
    return {k: getattr(args, k, None) for k in
            ("cwd", "purpose", "prompt_file", "model", "uses", "expect_every", "ends", "tickets", "writes",
             "sites", "deny", "max_runtime", "budget_usd", "max_per_day", "kind")}


def _triggers(args) -> dict:
    return {k: v for k, v in (("mail", args.mail), ("every", args.every), ("at", args.at)) if v is not None}


def _sync(store, name: str) -> str:
    """Bring the job's generated timer in line (after add / set / retire / resume)."""
    from . import jobtimer
    return "\n".join(jobtimer.try_sync(store, [name]))


def line(j: dict) -> str:
    bits = [f"{j['name']:<22} {jobs.state(j):<8} {j['kind']:<8}"]
    if j["last_run"]:
        bits.append(f"last {j['last_run'][:16].replace('T', ' ')} {j['last_outcome']}")
    elif j["last_check"]:
        bits.append(f"checked {j['last_check'][:16].replace('T', ' ')}")
    else:
        bits.append("never run")
    bits.append(j["purpose"])
    return "  ".join(bits)


def detail(j: dict, runs: list[dict]) -> str:
    rows = [("name", j["name"]), ("state", jobs.state(j)), ("kind", j["kind"]), ("purpose", j["purpose"]),
            ("cwd", j["cwd"]), ("tickets", j["tickets"] or f"{j['cwd']} (default)")]
    for k in ("prompt_file", "model", "deny", "expect_every", "ends", "budget_usd"):
        if j[k] is not None:
            rows.append((k.replace("_", "-"), j[k]))
    for k, v in j["triggers"].items():
        rows.append((f"trigger {k}", v))
    for k in jobs.LISTS:
        if j[k]:
            rows.append((k, ", ".join(j[k])))
    if j["extra"].get("command"):
        rows.append(("command", j["extra"]["command"]))
    if j["extra"].get("sandbox") == "on":
        from .sandbox import why_not
        rows.append(("sandbox", "on" + (f" (but {why_not(j)})" if why_not(j) else "")))
    elif j["extra"].get("sandbox_exception"):
        rows.append(("sandbox", f"off by design: {j['extra']['sandbox_exception']}"))
    if j["triggers"].get("mail"):
        rows.append(("mail since", j["extra"].get("mail_since") or j["created"]))
    rows += [("max-runtime", j["max_runtime"]), ("max-per-day", j["max_per_day"]), ("created", j["created"])]
    if j["paused"]:
        rows.append(("paused", f"{j['paused']['time']} by {j['paused']['by']}"))
    if j["retired"]:
        rows.append(("retired", j["retired"]))
    for k in ("last_run", "last_outcome", "last_summary", "last_good", "last_check"):
        if j[k]:
            rows.append((k.replace("_", " "), j[k]))
    out = [f"{k + ':':<16}{v}" for k, v in rows]
    if runs:
        out.append("runs:")
        out += [f"  {(r['at'] or '')[:16].replace('T', ' ')}  {r['status']:<8} {r['summary'][:100]}" for r in runs]
    return "\n".join(out)


def _print(args, data, text: str) -> None:
    if args.json:
        print(json.dumps(data, indent=1, ensure_ascii=False))
    elif text:
        print(text)


def run(args, store) -> int:
    c = args.job_cmd
    if c == "add":
        if not args.cwd:
            raise TodoError("--cwd is required")
        j = jobs.add(store, args.name, **{k: v for k, v in _fields(args).items() if k != "purpose" and v is not None},
                     purpose=args.purpose or "", triggers=_triggers(args), command=args.command,
                     sandbox=args.sandbox, sandbox_exception=args.sandbox_exception)
        note = _sync(store, j["name"])
        _print(args, j, f"added job {j['name']}\n" + detail(j, []) + (f"\n{note}" if note else ""))
    elif c == "set":
        f = _fields(args)
        j = jobs.set_fields(store, args.name, f, _triggers(args), command=args.command, sandbox=args.sandbox,
                               sandbox_exception=args.sandbox_exception)
        note = _sync(store, j["name"])
        _print(args, j, f"updated job {j['name']}\n" + detail(j, jobs.runs(store, j["name"], 3)) + (f"\n{note}" if note else ""))
    elif c == "list":
        from . import cli_admin
        cli_admin.jobs_list(args, store, line)   # the app's Jobs overview (jobs_api.build)
    elif c == "activity":
        from . import cli_runs
        cli_runs.cmd_job_activity(args, store)
    elif c == "show":
        j = jobs.get(store, args.name)
        rs = jobs.runs(store, args.name)
        from . import jobtimer
        tm = jobtimer.status(j["name"]) if jobtimer.calendars(j) else {}
        text = detail(j, rs)
        if jobtimer.calendars(j):
            units = ", ".join(jobtimer.job_timers(j["name"])) or jobtimer.timer_unit(j["name"])
            text += (f"\ntimer:          {units} {tm['active']}, next {tm['next'] or '?'}, "
                     f"last {tm['last'] or 'never'}" if tm else "\ntimer:          not generated yet (`todo job timers --sync`)")
        _print(args, {**j, "runs": rs, **({"timer": tm} if tm else {})}, text)
    elif c == "report":
        j = jobs.report(store, args.name, args.outcome, args.summary, args.reason)
        _print(args, j, f"{args.name}: {args.outcome}")
    elif c == "check":
        j = jobs.check(store, args.name)
        _print(args, j, f"{args.name}: checked {j['last_check']}")
    elif c in ("pause", "resume"):
        if bool(args.name) == bool(args.all):
            raise TodoError(f"{c}: give a job name or --all")
        if args.all:
            from . import jobpause
            if args.name:
                raise TodoError(f"{c}: give a job name or --all")
            res = jobpause.pause_all(store) if c == "pause" else jobpause.resume_all()
            _print(args, res, ("Pause all is on" + (f"; stopped {', '.join(res['stopped'])}" if res["stopped"] else ""))
                   if c == "pause" else "Pause all is off")
            return 0
        names = (jobs.pause if c == "pause" else jobs.resume)(store, args.name)
        note = _sync(store, args.name) if c == "resume" else ""   # a retired job coming back gets its timer again
        _print(args, {"jobs": names}, f"{c}d: {', '.join(names) or 'nothing to change'}" + (f"\n{note}" if note else ""))
    elif c == "retry":
        from . import jobpause
        res = jobpause.retry(store, args.name)
        _print(args, res, f"{args.name}: {'started' if res['started'] else 'not started'} ({res['detail']})")
        return 0 if res["started"] else 75
    elif c == "trip":
        names = jobs.pause(store, args.name, by="tripwire", reason=args.reason)
        _print(args, {"jobs": names}, f"tripped: {', '.join(names)}")
    elif c == "retire":
        j = jobs.retire(store, args.name)
        note = _sync(store, j["name"])
        _print(args, j, f"retired {j['name']} ({j['retired']})" + (f"\n{note}" if note else ""))
    elif c == "seen":
        jobs.get(store, args.name)
        added = jobs.acknowledge(store, args.name, args.kind, args.add.split(",")) if args.add else None
        rows = jobs.seen(store, args.name, None if args.kind == "all" else args.kind)
        text = "\n".join(f"{r['time'][:16].replace('T', ' ')}  {r['kind']:<11} {r['key']}" for r in rows)
        _print(args, {"seen": rows, **({"added": added} if added is not None else {})},
               (f"added {added}\n" if added is not None else "") + (text or f"{args.name}: nothing acknowledged"))
    elif c == "due":
        jobs.get(store, args.name)
        if args.clear and args.when:
            raise TodoError("due: --clear takes no date")
        if (args.replace and not args.when) or (args.when and not args.text):
            raise TodoError("due: give DATE and TEXT")
        if args.when:
            jobs._check_date("due", args.when)
        if args.clear or args.replace:
            jobs.replace_due(store, args.name, [])
        if args.when:
            jobs.add_due(store, args.name, args.when, " ".join(args.text))
        rows = jobs.pending_due(store, args.name)
        _print(args, [{"due": d, "text": t} for d, t in rows],
               "\n".join(f"{d:<16}  {t}" for d, t in rows) or f"{args.name}: no follow-ups")
    elif c == "timers":
        from . import jobtimer
        changes = jobtimer.sync(store) if args.sync else []
        rows = []
        for j in jobs.listing(store):
            if jobtimer.calendars(j):
                rows.append({"name": j["name"], "schedule": jobtimer.describe(j), "timer": jobtimer.timer_unit(j["name"]),
                             **jobtimer.status(j["name"])})
        text = "\n".join(changes + [f"{r['name']:<22} {r['schedule']:<24} " + (f"{r['active']}, next {r['next'] or '?'}"
                                    if r.get("active") else "no timer") for r in rows])
        _print(args, {"changes": changes, "timers": rows}, text or "no scheduled jobs")
    elif c == "run":
        from . import jobrun
        return jobrun.run_job(store, args.name, args.reason, args.prompt_file, args.model, args.now)
    elif c == "busy":
        try:
            why = jobs.busy(store, args.name)
        except TodoError as e:   # unknown job: exit 2, so 1 can only mean "not busy"
            print(f"todo: {e}", file=sys.stderr)
            return 2
        _print(args, {"busy": bool(why), "why": why},
               "\n".join(why) if why else f"{args.name} is not busy")
        return 0 if why else 1
    return 0
