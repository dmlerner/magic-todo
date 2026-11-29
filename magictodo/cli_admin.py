"""`todo settings`, `todo usage`, `todo quota`, `todo outbox`, the jobs overview behind `todo job list` and
`todo artifact url`: the app's Settings, usage meter, Outbox and Jobs screens from the command line
(docs/cli-parity.md). Each calls the function its route calls, and `--json` prints that route's body."""

from __future__ import annotations

import argparse
import json

from . import artifacts, dispatch, engine, jobs, jobs_api, offline, outbox, refs, savedviews, usage, views
from .model import NotFound, TodoError


def _emit(args, data, text: str) -> None:
    if args.json:
        print(json.dumps(data, indent=1, ensure_ascii=False))
    elif text:
        print(text)


def add_parser(sub, common) -> None:
    p = sub.add_parser("settings", help="how Claude-assigned tasks run: no args shows them, KEY=VALUE changes "
                                        "(" + ", ".join(dispatch.SETTINGS) + "; model none clears)")
    p.add_argument("pairs", nargs="*", metavar="KEY=VALUE")
    common(p)
    p = sub.add_parser("usage", help="the Claude plan's weekly usage and whether it is on track")
    common(p)
    p = sub.add_parser("quota", help="the quota rules for what magic-todo starts: the 90%% reserve, runaway "
                                     "pauses and the biggest spenders; approve or stop a paused task or job")
    p.add_argument("verdict", nargs="?", choices=("approve", "stop"))
    p.add_argument("key", nargs="?", help="the pause, e.g. task:ab12 or job:househunt (no args lists them)")
    common(p)
    p = sub.add_parser("hide", help="hide tasks, tickets, jobs (any ref) from every list until unhidden; "
                                    "nothing else about them changes (PUT /api/refs/REF)")
    p.add_argument("refs", nargs="+", metavar="REF", help="a task id or title words, a ticket id (MTD-7ln4cv), or kind:id (job:nightly-review)")
    p.add_argument("--scope", default="", choices=refs.SCOPES, help="for app chrome: one layout class (default every device)")
    common(p)
    p = sub.add_parser("unhide", help="show hidden things again")
    p.add_argument("refs", nargs="+", metavar="REF")
    p.add_argument("--scope", default="", choices=refs.SCOPES)
    common(p)
    p = sub.add_parser("hidden", help="what is hidden, newest first (GET /api/refs?hidden=1)")
    common(p)
    p = sub.add_parser("link", help="print the permanent link of a task, ticket, job, doc, view ... (GET /api/refs/REF)")
    p.add_argument("ref", metavar="REF")
    common(p)
    p = sub.add_parser("offline", help="the app's offline alerts, newest first, each with its verdict (GET /api/offline-events); "
                                       "`offline analyze [ID | --pending]` judges them (POST /api/offline-events/ID/analyze)")
    p.add_argument("-n", type=int, default=20, help="how many to list (default 20)")
    os_ = p.add_subparsers(dest="offline_cmd")
    o = os_.add_parser("analyze", help="judge one event (id or unique prefix), or --pending: every un-analyzed one "
                                       "that has ended (the daily timer's job); events close in time share one claude call")
    o.add_argument("id", nargs="?")
    o.add_argument("--pending", action="store_true")
    common(o)
    common(p)
    p = sub.add_parser("outbox", help="what unattended sessions did outside this machine, newest first")
    p.add_argument("-n", type=int, default=20, help="how many entries (default 20)")
    common(p)
    p = sub.add_parser("view", help="saved views: a name, a filter, a layout (GET/PUT/DELETE /api/views)")
    vs = p.add_subparsers(dest="view_cmd", required=True)
    v = vs.add_parser("list", help="the saved views")
    common(v)
    v = vs.add_parser("save", help="make a view, or change the fields given")
    v.add_argument("name")
    v.add_argument("query", nargs="?", help="the filter, e.g. 'who:me due:<2w' (see `todo list -f`)")
    v.add_argument("--layout", choices=savedviews.LAYOUTS)
    v.add_argument("--sort", choices=[s for s in savedviews.SORTS if s])
    g = v.add_mutually_exclusive_group()
    g.add_argument("--pin", dest="pin", action="store_true", default=None, help="show it in the sidebar / chip row")
    g.add_argument("--unpin", dest="pin", action="store_false")
    common(v)
    v.add_argument("--slug", help="its address: #/SLUG")
    v.add_argument("--key", help="its chord: g then this letter")
    v.add_argument("--icon")
    v.add_argument("--group", choices=[g for g in savedviews.GROUPS if g])
    v.add_argument("--header", help="the one element above the list (week, usage)")
    v.add_argument("--badge", help="the section counted on its pin")
    v.add_argument("--sections", metavar="JSON", help='[{"name": "Needs you", "query": "needs:me", "cap": 7}, ...]')
    v.add_argument("--position", type=int, help="place it among the views (1 = first)")
    v = vs.add_parser("show", help="one view as a record: filter, sections, group, caps, header, badge, key; "
                                   "--items: what it lists now (engine.py)")
    v.add_argument("name")
    v.add_argument("--items", action="store_true", help="list the view's items, section by section, as the app draws them")
    v.add_argument("-q", "--query", dest="typed", metavar="FILTER", help="with --items: narrow every section (what is typed)")
    v.add_argument("--group", help="with --items: group by this instead (list|status|due|who|priority|tag|day)")
    v.add_argument("--section", metavar="SLUG", help="with --items: that section alone, uncapped")
    common(v)
    v = vs.add_parser("pin", help="pin a view to the navigation (or --unpin), optionally at a --position")
    v.add_argument("name")
    v.add_argument("--unpin", action="store_true")
    v.add_argument("--position", type=int, help="1 = first")
    common(v)
    v = vs.add_parser("reset", help="put a built-in view back as shipped")
    v.add_argument("name")
    common(v)
    v = vs.add_parser("rm", help="remove a view (built-ins can't be removed, only reset)")
    v.add_argument("name")
    common(v)


def _changes(pairs: list[str]) -> dict:
    out: dict = {}
    for s in pairs:
        k, eq, v = s.partition("=")
        if not eq:
            raise TodoError(f"{s!r}: say KEY=VALUE, e.g. max_parallel=3")
        if k not in dispatch.SETTINGS:
            raise TodoError(f"unknown setting {k!r}; one of {', '.join(dispatch.SETTINGS)}")
        if k == "model":
            out[k] = None if v.strip().lower() in ("", "none") else v.strip()
        elif k in dispatch.CHOICES:
            out[k] = v.strip().lower()
        else:
            try:
                out[k] = int(v)
            except ValueError:
                raise TodoError(f"{k} must be a whole number from "
                                f"{dispatch.SETTINGS[k][0]} to {dispatch.SETTINGS[k][1]}") from None
    return out


def cmd_settings(args, store) -> None:
    if args.pairs:
        dispatch.save_settings(_changes(args.pairs))
    v = dispatch.settings_view(store)
    rows = []
    for k, val in v["settings"].items():
        lim = v["limits"][k]
        choices = lim[1:] if k == "model" else lim if k in dispatch.CHOICES else None
        rows.append(f"{k:<19} {val if val is not None else 'default'}   "
                    f"({'one of ' + ', '.join(map(str, choices)) if choices else f'{lim[0]} to {lim[1]}'})")
    rows.append(f"running now: {len(v['running'])}   waiting: {len(v['waiting'])}   launches today: {v['launches_today']}")
    for r in v["running"]:
        rows.append(f"  running  {r['task']}  {r['title']}")
    for tid, why in v["waiting"].items():
        rows.append(f"  waiting  {tid}  {why}")
    _emit(args, v, "\n".join(rows))


def cmd_usage(args, store) -> None:
    s = usage.state()
    s = {**s, "history": usage.history(s)}   # same body as GET /api/usage (todo vffj)
    skip = ("series", "days")
    bits = [f"{k}: {v}" for k, v in s.items() if not isinstance(v, (dict, list)) and k not in skip and v is not None]
    _emit(args, s, "\n".join(bits) or "no usage data")


def cmd_quota(args, store) -> None:
    from . import quota
    trip = None
    if args.verdict:
        if not args.key:
            raise TodoError("say which pause: todo quota approve task:ID (todo quota lists them)")
        trip = quota.answer(args.key, args.verdict, store)
    q = quota.status(store)
    body = {"trip": trip, **q} if trip else q
    _emit(args, body, quota_text(q, trip))


def quota_text(q: dict, trip: dict | None = None) -> str:
    lines = []
    r = q["rules"]
    if trip:
        base = r["job_usd"] if trip["key"].startswith("job:") else r["task_usd"]
        lines.append(f"{trip['key']}: {trip['status']}"
                     + (f", cap now ${trip.get('approved_usd', 0) + base:.0f}" if trip["status"] == "approved" else ""))
    p = q.get("plan") or {}
    stale = " (from the last login, may be out of date)" if p.get("stale") or p.get("source") == "login" else ""
    label = f" ({p['label']})" if p.get("label") and p["label"] != p.get("name") else ""
    lines.append(f"plan: {p.get('name') or 'unknown'}{label}"
                 + (f" (${p['usd_month']}/month)" if p.get("usd_month") else "") + stale)
    w = q["week"]
    used = "?" if w["used_pct"] is None else f"{w['used_pct']:.0f}%"
    lines.append(f"week: {used} used, resets {(w.get('resets') or '?').replace('T', ' ')[:16]}"
                 + (" (stale reading)" if w.get("stale") else ""))
    lines.append(f"reserve: managed work pauses at {q['reserve_pct']:.0f}%; the rest is yours")
    lines.append(f"hold: {q['hold']}" if q["hold"] else "hold: none, managed work may start")
    lines.append(f"runaway pause: a task at ${r['task_usd']:.0f} (~{r['task_pct']}% of the week) or "
                 f"${r['burn_usd']:.0f} in {r['burn_h']:g} h; a job at ${r['job_usd']:.0f} in 24 h (~{r['job_pct']}%)")
    for t in q["trips"]:
        lines.append(f"  {t['status']:<9} {t['key']:<22} {t.get('title') or ''}: {t.get('why')}")
    if q["top_tasks"]:
        lines.append("biggest tasks (30 days, API-equivalent $):")
        lines += [f"  ${t['usd']:>6.2f}  (3 h ${t['burn_usd']:.2f})  {t['task']}  {t['title'] or ''}" for t in q["top_tasks"]]
    if q["top_jobs"]:
        lines.append("biggest jobs (24 h):")
        lines += [f"  ${j['usd_24h']:>6.2f}  {j['job']}" for j in q["top_jobs"]]
    if q.get("pace_hint"):
        lines.append(f"pace (for your information; holds nothing): {q['pace_hint']}")
    return "\n".join(lines)


def cmd_outbox(args, store) -> None:
    cache = None
    import os
    if not os.environ.get("MAGICTODO_OUTBOX_NO_GMAIL"):
        cache = outbox.SentCache()
        cache.refresh()   # in the foreground: no server to warm it
    body = outbox.build(store, cache, args.n)
    lines = [f"{e['time'][:16].replace('T', ' ')}  {e['kind']:<7} {'ok ' if e.get('ok') else 'BAD'} "
             f"{e.get('job') or '-':<14} {e['title']}" for e in body["entries"]]
    lines += [f"note: {e}" for e in body["errors"]]
    _emit(args, body, "\n".join(lines) or "nothing went out")


def cmd_view(args, store) -> None:
    if args.view_cmd == "save":
        extra = {k: getattr(args, k) for k in ("slug", "key", "icon", "group", "header", "badge")}
        if args.sections is not None:
            try:
                extra["sections"] = json.loads(args.sections)
            except ValueError as e:
                raise TodoError(f"--sections is not JSON: {e}") from None
        v, created = savedviews.save(store, args.name, args.query, args.layout, args.sort, args.pin, **extra)
        if args.position is not None:
            v = savedviews.pin(store, v["name"], v["pinned"], args.position)
        _emit(args, {"view": v, **savedviews.list_views(store)},
              f"{'saved' if created else 'updated'} view {_view_line(v)}")
    elif args.view_cmd == "show":
        v = savedviews.find(store, args.name)
        if args.items:
            body = engine.items(store, v, views.today(), typed=args.typed, group=args.group, section=args.section)
            _emit(args, body, _items_text(body))
        else:
            _emit(args, {"view": v}, _view_detail(v))
    elif args.view_cmd == "pin":
        v = savedviews.pin(store, args.name, not args.unpin, args.position)
        _emit(args, {"view": v, **savedviews.list_views(store)},
              f"{'unpinned' if args.unpin else 'pinned'} view {_view_line(v)}")
    elif args.view_cmd == "reset":
        v = savedviews.reset(store, args.name)
        _emit(args, {"view": v, **savedviews.list_views(store)}, f"reset view {_view_line(v)}")
    elif args.view_cmd == "rm":
        v = savedviews.remove(store, args.name)
        _emit(args, {"removed": v, **savedviews.list_views(store)}, f"removed view {v['name']}")
    else:
        body = savedviews.list_views(store)
        _emit(args, body, "\n".join(_view_line(v) for v in body["views"]) or "no saved views")


def _view_line(v: dict) -> str:
    kind = ", ".join(x for x in (v["layout"], v["sort"], f"group {v['group']}" if v["group"] else "",
                                 (f"#/{v['slug']}" if v["builtin"] else f"view:{v['slug']}") if v["slug"] else "", f"g {v['key']}" if v["key"] else "",
                                 "pinned" if v["pinned"] else "", "built-in" if v["builtin"] else "") if x)
    return f"{v['name']}  [{kind}]  {v['query'] or '(everything)'}"


def _items_text(body: dict) -> str:
    """A view's items as the app lists them: a header per section (its count, and how many more the cap hides),
    then each row indented by depth, with the parent's title when the parent is not listed."""
    lines = [f"{body['view']}: {body['count']}"]
    for s in body["sections"]:
        more = s["count"] - len(s["rows"])
        lines.append(f"\n{s['name']} ({s['count']}{f', {more} more' if more else ''})")
        for r in s["rows"]:
            bits = [r["due"][:10] if r["due"] else "", "!" if r["priority"] == "high" else "",
                    "@claude" if r["assignee"] == "claude" else "", f"(in {r['context']})" if r["context"] else ""]
            mark = "x" if r["status"] == "done" else " "
            lines.append(f"  {'  ' * r['depth']}{r['id']}  [{mark}] {r['title']}" + "".join(f"  {b}" for b in bits if b))
    return "\n".join(lines)


def _view_detail(v: dict) -> str:
    lines = [_view_line(v)]
    if v["header"] or v["badge"] or v["icon"]:
        lines.append(f"  header {v['header'] or '-'}  badge {v['badge'] or '-'}  icon {v['icon'] or '-'}")
    for s in v["sections"]:
        lines.append(f"  {s['name']:<14} {s['query'] or '(all)'}" + (f"  cap {s['cap']}" if s["cap"] else ""))
    return "\n".join(lines)


def cmd_hide(args, store) -> None:
    hide = args.cmd == "hide"
    done = []
    for word in args.refs:
        ref = refs.from_word(store, word)
        done.append(refs.set_state(store, ref, hidden=hide, scope=args.scope, source=args.source))
    _emit(args, {"refs": done}, "\n".join(f"{'Hidden' if hide else 'Shown again'}: {r['title']} ({r['ref']})" for r in done))


def cmd_hidden(args, store) -> None:
    body = refs.rows(store, hidden=True)
    lines = [f"{r['ref']}  {r['title']}  {(r['updated'] or '')[:16].replace('T', ' ')}"
             + (f"  [{r['scope']}]" if r["scope"] else "") for r in body["refs"]]
    _emit(args, body, "\n".join(lines) or "Nothing is hidden.")


def cmd_link(args, store) -> None:
    r = refs.resolve(store, refs.from_word(store, args.ref))
    _emit(args, r, r["url"])


def run_offline(args, store) -> int:
    if getattr(args, "offline_cmd", None) == "analyze":
        if bool(args.id) == bool(args.pending):
            raise TodoError("say an event id, or --pending")
        res = offline.analyze_pending(store) if args.pending else offline.analyze_events(store, [offline.resolve(store, args.id)])
        lines = [f"{','.join(r['ids'])}: {r['status']}"
                 + (f" ({r['why']})" if r.get("why") else "")
                 + (f" {r['verdicts']}" if r.get("verdicts") else "") + (f" ticket {r['ticket']}" if r.get("ticket") else "")
                 for r in res]
        _emit(args, {"results": res}, "\n".join(lines) or "Nothing to analyze.")
        return 1 if any(r["status"] == "error" for r in res) else 0
    body = offline.list_events(store, args.n)
    _emit(args, body, "\n".join(offline.line(e) for e in body["events"]) or "No offline alerts logged.")
    return 0


def run(args, store) -> None:
    if args.cmd == "view":
        return cmd_view(args, store)
    if args.cmd in ("hide", "unhide"):
        return cmd_hide(args, store)
    if args.cmd == "hidden":
        return cmd_hidden(args, store)
    if args.cmd == "link":
        return cmd_link(args, store)
    {"settings": cmd_settings, "usage": cmd_usage, "quota": cmd_quota, "outbox": cmd_outbox}[args.cmd](args, store)


# --- todo job list: the jobs overview --------------------------------------------------------

def jobs_list(args, store, line) -> None:
    """The app's Jobs overview, without the jobs hidden with Hide (`job:NAME`) unless --hidden (then marked).
    Problems are listed either way: a hidden job that breaks still needs looking at."""
    body = jobs_api.build(store)
    hidden = refs.hidden_ids(store, "job")
    left_out = 0
    if getattr(args, "hidden", False):
        body = {**body, "jobs": [{**j, "hidden": True} if j["name"] in hidden else j for j in body["jobs"]]}
    else:
        keep = [j for j in body["jobs"] if j["name"] not in hidden]
        left_out = len(body["jobs"]) - len(keep)
        body = {**body, "jobs": keep, "left_out": left_out}
    retired = []
    if args.all:
        live = {j["name"] for j in body["jobs"]}
        retired = [j for j in jobs.listing(store, True) if j["name"] not in live]
        if retired:
            body = {**body, "retired": retired}   # --all only: the app never lists them
    lines = [f"{j['name']:<22} {j['state']:<8} {j['kind']:<8} "
             + (f"last {j['last_run'][:16].replace('T', ' ')} {j['last_outcome']}" if j["last_run"] else "never run")
             + f"  {j['purpose']}" + ("  [hidden]" if j.get("hidden") else "") for j in body["jobs"]]
    lines += [line(j) for j in retired]
    lines += [f"{x}" for k in ("orphans", "unregistered") for x in body[k]]
    if body["problems"]:
        lines.append("problems:")
        lines += [f"  {p['kind']} {p['name']}: {p['state']}, {p['why']}" for p in body["problems"]]
    if body["deps"]:
        lines.append("dependencies: " + ", ".join(f"{n} {'ok' if d['ok'] else 'DOWN'}" for n, d in body["deps"].items()))
    if left_out:
        lines.append(f"{left_out} hidden job{'s' if left_out != 1 else ''} left out (`--hidden` lists them; `todo hidden`)")
    _emit(args, body, "\n".join(lines) or "no jobs registered")


# --- todo artifact url ---------------------------------------------------------------------------

def artifact_url(args, store) -> None:
    a = store.artifact(int(args.target))
    if not a:
        raise NotFound(f"no artifact {args.target}")
    url = artifacts.drive_url(store, a)
    _emit(args, {"url": url}, url or "not on Drive yet")
