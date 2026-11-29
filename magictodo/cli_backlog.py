"""`todo backlog`: the self-running Pebble backlog (backlog.py, docs/backlog.md).

    todo backlog                          what it does now: hints, the judge's last call, projects, claims, log (GET /api/backlog)
    todo backlog tick [--dry-run]         one pass (the todo-backlog timer runs this every 10 minutes)
    todo backlog project PATH on|off|default   work a project's tickets or not (PUT /api/backlog/projects)
    todo backlog compare [--split DATE] [--days N]   ticket runs before vs after a date: cost per closed
                                          ticket, close and retry rate, by model (backlog_stats.py, todo zcm5)

The kill switch is a setting: `todo settings backlog=off` (on | review | off). backlog_per_day,
backlog_parallel, backlog_review_days, backlog_stale_h and backlog_max_tries are hints for the
judge (backlog_judge.py), and the fallback's rules when the judge can't answer.
"""

from __future__ import annotations

import json

import datetime as dt

from . import backlog, backlog_stats


def add_parser(sub, common) -> None:
    p = sub.add_parser("backlog", help="the self-running Pebble backlog: status, tick, per-project on/off")
    common(p)
    bs = p.add_subparsers(dest="backlog_cmd")
    t = bs.add_parser("tick", help="one pass: reconcile runs, release stale claims, start ready tickets, reviews")
    t.add_argument("--dry-run", action="store_true", help="say what it would do; write nothing")
    common(t)
    s = bs.add_parser("status", help="settings, today's cap, projects, claims, recent log (the default)")
    common(s)
    pr = bs.add_parser("project", help="set a project on, off, or back to the default rule")
    pr.add_argument("path", help="the project folder (absolute, or relative to life/)")
    pr.add_argument("mode", choices=("on", "off", "default"))
    common(pr)
    c = bs.add_parser("compare", help="ticket runs before vs after a date: $ per closed ticket, close and retry rate, by model")
    c.add_argument("--split", help="the date between the windows (default 2026-11-28, the first full day of backlog_model=sonnet)")
    c.add_argument("--days", type=int, default=7, help="days on each side (default 7)")
    common(c)


def _emit(args, data, lines: list[str]) -> None:
    if getattr(args, "json", False):
        print(json.dumps(data, indent=1, ensure_ascii=False, default=str))
    else:
        print("\n".join(lines))


def status_lines(v: dict) -> list[str]:
    s = v["settings"]
    j = v.get("judge") or {}
    out = [f"backlog={s['backlog']}   hints for the judge: per_day {s['backlog_per_day']}, parallel {s['backlog_parallel']}, "
           f"review every {s['backlog_review_days']} d, stale after {s['backlog_stale_h']} h, tries {s['backlog_max_tries']}",
           f"ticket sessions run on: {s.get('backlog_model') or 'default'} (backlog_model; a hard ticket or a retry "
           f"after a cheaper model's failure goes to opus)",
           f"today: {v['started_today']} started   last tick: {v['last_tick'] or 'never'}",
           "judge: " + (f"{j.get('source')} at {str(j.get('at'))[:16]}"
                        + (f", hold: {j['hold']}" if j.get("hold") else "")
                        + (f" (judge failed: {j['error']})" if j.get("error") else "") if j else "not asked yet"),
           "", "projects:"]
    for p in sorted(v["projects"], key=lambda p: (not p["on"], p["rel"])):
        out.append(f"  {'ON ' if p['on'] else 'off'}  {p['rel']:<34} ready {p['ready']:>2}  blocked {p['blocked']:>2}  "
                   f"({p['why']})")
    out.append("")
    out.append(f"in flight: {len(v['claims'])}")
    for c in v["claims"]:
        out.append(f"  {c['ticket']}  task {c['task']} [{c.get('task_status')}, {c.get('assignee') or 'handed back'}]  "
                   f"{c.get('title', '')}")
    if v["log"]:
        out += ["", "recent:"] + [f"  {e['at'][:16]}  {e['text']}" for e in v["log"][-10:]]
    return out


def run(args, store) -> int:
    cmd = args.backlog_cmd or "status"
    if cmd == "tick":
        r = backlog.tick(store, dry_run=args.dry_run)
        head = f"backlog={r['mode']}" + (" (dry run)" if r["dry_run"] else "")
        if r.get("skipped"):
            head += f": skipped, {r['skipped']}"
        else:
            head += f"; {r['started_today']} started today; {r['in_flight']} in flight before"
            if r.get("decided_by"):
                head += f"; decided by {r['decided_by']}"
            if r.get("hold"):
                head += f"; hold: {r['hold']}"
        _emit(args, r, [head] + [f"  {x}" for x in r["did"]] + ([] if r["did"] or r.get("skipped") else ["  nothing to do"]))
    elif cmd == "compare":
        split = dt.date.fromisoformat(args.split) if args.split else backlog_stats.SWITCH
        c = backlog_stats.compare(store, split=split, days=args.days)
        _emit(args, c, backlog_stats.lines(c))
    elif cmd == "project":
        r = backlog.set_project(args.path, args.mode)
        _emit(args, r, [f"{r['path']}: {r['mode']}"])
    else:
        v = backlog.status(store)
        _emit(args, v, status_lines(v))
    return 0
