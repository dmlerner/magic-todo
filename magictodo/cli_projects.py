"""`todo projects`: every project with Claude work running or queued, each with an ETA range
(projects.py, docs/projects.md). The same as GET /api/projects.

    todo projects                 every project with work running or queued (GET /api/projects)
    todo projects --all           also projects nothing is set to work (GET /api/projects?all=1)
    todo projects NAME            one project (a path fragment) or a ticket / epic id, in detail
                                  (GET /api/projects/{name})
    todo projects --backtest      replay past ETAs against when the work really finished, and sweep
                                  the pace factors (eta_backtest.py; CLI only: a slow analysis, ~30 s)
    todo doc PROJECT              a project's Markdown docs (GET /api/pebble/{project}/docs; projdocs.py)
    todo doc PROJECT PATH         one of them, as text (GET /api/pebble/{project}/doc?path=PATH)

`todo state`: each project's State doc (projstate.py, docs/project-state.md).

    todo state                    every project that has one: when it was written, jobs waiting
    todo state PROJECT            its State doc (GET /api/projects/{name}/state)
    todo state PROJECT --refresh  rewrite it now, here, with one claude -p (POST .../state starts
                                  the same in the background)
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

from . import projects
from .model import TodoError


def add_parser(sub, common) -> None:
    p = sub.add_parser("projects", help="projects with Claude work running or queued, each with an ETA; "
                                        "or one project / epic: todo projects MTD-08toew")
    p.add_argument("name", nargs="?", help="a project (path fragment, e.g. magic-todo) or a ticket / epic id")
    p.add_argument("--all", action="store_true", help="also projects nothing is set to work")
    p.add_argument("--backtest", action="store_true",
                   help="replay past ETAs against when the work really finished (docs/projects.md 'Backtest')")
    common(p)

    p = sub.add_parser("doc", help="a project's Markdown docs (top level and docs/), or one of them: "
                                   "todo doc magic-todo docs/plan.md")
    p.add_argument("project", help="a project key (its folder name, as `todo ticket list` shows it)")
    p.add_argument("path", nargs="?", help="a .md file under the project's folder, e.g. docs/plan.md")
    p.add_argument("--cached", action="store_true", help="the Pebble index the app last read; no pb call")
    common(p)


def run_doc(args) -> int:
    from . import cli_ticket, projdocs
    idx = cli_ticket.index(cached=args.cached)
    if args.path:
        v = projdocs.doc(idx, args.project, args.path)
        text = [v["text"].rstrip("\n")]
    else:
        v = projdocs.docs(idx, args.project)
        text = [f"{d['path']:<44} {d['title'] or ''}" for d in v["docs"]] or [f"no Markdown docs in {v['folder']}"]
    print(json.dumps(v, indent=1, ensure_ascii=False) if getattr(args, "json", False) else "\n".join(text))
    return 0


def add_state_parser(sub, common) -> None:
    p = sub.add_parser("state", help="a project's State doc: what works, what changed, what is in flight, "
                                     "what waits on Alex (docs/project-state.md)")
    p.add_argument("name", nargs="?", help="a project (path fragment, e.g. magic-todo); none: list them all")
    p.add_argument("--refresh", action="store_true", help="rewrite it now with one claude -p (sonnet)")
    common(p)


def run_state(args, store) -> int:
    from . import projstate
    as_json = getattr(args, "json", False)
    if not args.name:
        if args.refresh:
            raise TodoError("--refresh needs a project")
        rows = [projstate.view(store, Path(p)) for p in store.states()]
        if as_json:
            print(json.dumps({"states": rows}, indent=1, ensure_ascii=False, default=str))
        else:
            for r in rows:
                extra = [f"{r['pending']} job(s) waiting" if r["pending"] else None,
                         f"last try failed: {r['error']}" if r["error"] else None]
                print(f"{r['rel']}: {'written ' + r['updated_at'][:16] if r['updated_at'] else 'not written yet'}"
                      + "".join(f"; {x}" for x in extra if x))
            if not rows:
                print("no project has a State doc yet: one is written after a job's commits land")
        return 0
    root = projstate.resolve(store, args.name)
    if args.refresh:
        res = projstate.refresh(store, root, force=True)
        if res["status"] in ("held", "error", "busy"):
            msg = {"busy": "another refresh of this project is running"}.get(res["status"], res.get("why"))
            print(json.dumps(res, indent=1) if as_json else f"todo: State not refreshed ({res['status']}): {msg}",
                  file=None if as_json else sys.stderr)
            return 1
    v = projstate.view(store, root)
    if as_json:
        print(json.dumps(v, indent=1, ensure_ascii=False, default=str))
    else:
        print(f"# {v['rel']}: State" + (f" (written {v['updated_at'][:16]})" if v["updated_at"] else ""))
        print()
        print(v["body"] or "Not written yet. `todo state %s --refresh` writes it now." % args.name)
        if v["pending"] or v["error"]:
            print()
            print(f"({v['pending']} job(s) waiting to be folded in" + (f"; last try failed: {v['error']}" if v["error"] else "") + ")")
    return 0


def run(args, store) -> int:
    if args.backtest:
        from . import eta_backtest
        r = eta_backtest.report(store)
        print(json.dumps(r, indent=1, default=str) if getattr(args, "json", False) else "\n".join(eta_backtest.lines(r)))
        return 0
    if args.name:
        v = projects.one(store, args.name)
        text = projects.lines(v["project"], detail=True)
    else:
        v = projects.overview(store, every=args.all)
        b = v["backlog"]
        text = [f"backlog={b['mode']}, {b['started_today']} started today (hint {b['cap']}: {b['cap_why']})"]
        for r in v["projects"]:
            text += projects.lines(r)
        text.append("ETAs are ranges from the timing predictor, the longest blockedBy chain, jobs at once and "
                    "each project's pace; waits on Alex or a date are left out (docs/projects.md).")
    print(json.dumps(v, indent=1, ensure_ascii=False, default=str) if getattr(args, "json", False) else "\n".join(text))
    return 0
