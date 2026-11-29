"""Screenshots of every v2 screen at phone, tablet and desktop sizes, on the real server.

    web2/run shots [name ...] [--size phone]      seeded: a temp data dir with a realistic list
                                                  (MAGICTODO_TODAY=2026-11-09), its own
                                                  bin/todo-server serving web2/dist; writes
                                                  docs/design-v2/<name>-<size>.png
    web2/run shots --url http://127.0.0.1:8377/ --out DIR [name ...]
                                                  against a running server (the live one: from
                                                  this machine no token is needed). Scenes need
                                                  their tasks to exist (see SEED), so on live data
                                                  run only the ones that fit, or seed ZZ test tasks.

`?freeze` stops the clock and keeps notes up so shots repeat. Scenes that change data put it
back (Undo through the API) so the next scene starts from the same list.
"""
from __future__ import annotations

import argparse
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

from playwright.sync_api import Page, sync_playwright

ROOT = Path(__file__).resolve().parents[2]
TODAY = "2026-11-09"

SIZES = {
    "phone": dict(viewport={"width": 412, "height": 915}, device_scale_factor=2, is_mobile=True, has_touch=True),
    "tablet": dict(viewport={"width": 800, "height": 1280}, device_scale_factor=1, is_mobile=True, has_touch=True),
    "desktop": dict(viewport={"width": 1440, "height": 900}, device_scale_factor=1),
    "laptop": dict(viewport={"width": 1280, "height": 800}, device_scale_factor=1),   # only the shots that name it (cal-week-wide)
}

VIOLIN = """## Violin cases under $200 (4/4, full size)

**Short version:** get the **Bobelock 1047** if the violin rides the bus with you; get the **Gewa Air 1.7** if weight matters most.

| Case | Shell | Weight | Price | Why |
|---|---|---|---|---|
| [Bobelock 1047 Fiberglass](https://www.sweetwater.com/store/search?s=bobelock+1047) | Fiberglass, suspension | 2.6 kg | $189 | Best protection in budget |
| [Gewa Air 1.7](https://www.sharmusic.com/search?q=gewa+air) | Thermoplastic | 1.7 kg | $199 | Lightest here; real backpack straps |
| [Crossrock CRF1000VF](https://www.amazon.com/s?k=crossrock+crf1000vf) | Fiberglass | 2.3 kg | $159 | Good value; latches feel cheap |

### What I ruled out
- **Bam and Musafia**: lovely, but $450+.
- **Generic "hard foam" cases**: no suspension, bow holders snap.

STATUS: done"""

THANKSGIVING = "Is it **6 or 8 people** this year, and does anyone need **gluten-free**? The menu is drafted (`menu.md`); quantities depend on the head count."


def seed(env: dict) -> None:
    """A realistic list, made only through bin/todo (the one write path)."""
    def todo(*args, source="cli"):
        out = subprocess.run([str(ROOT / "bin/todo"), "--json", "--source", source, *args], env=env,
                             capture_output=True, text=True, check=True).stdout
        return json.loads(out) if out.strip() else None

    todo("add", "Clean toilets", "--every", "3w", "--due", "2026-06-12", "--list", "house", "--tag", "cleaning",
         "--notes", "Blue Lysol and the pumice stone are **under the upstairs sink**. Do the ring under the rim "
                    "with the stone, not the brush.\n\nDownstairs half bath counts too.")
    for d, src in (("2026-06-13", "cli"), ("2026-07-04", "web"), ("2026-07-27", "web"), ("2026-08-17", "ha"),
                   ("2026-09-10", "web"), ("2026-10-05", "keep")):
        todo("done", "Clean toilets", "--at", d, source=src)
    for s in ("Upstairs bathroom", "Downstairs half bath", "Restock toilet bowl cleaner"):
        todo("add", s, "--parent", "Clean toilets")
    todo("done", "Restock toilet bowl cleaner")
    todo("add", "Call dentist to move the cleaning", "--due", "2026-11-06", "--list", "health", "--tag", "phone",
         "--notes", "Dr. Huang's office, (408) 555-0148. Any Tuesday or Thursday morning in December.")
    todo("add", "Renew car registration", "--due", "2026-11-08", "--list", "errands", "--tag", "car")
    todo("add", "Change bed sheets", "--every", "1w", "--due", "2026-10-26", "--list", "house")
    todo("done", "Change bed sheets", "--at", "2026-11-02")
    todo("add", "Replace coffee maker air filter", "--every", "2w", "--due", "2026-10-12", "--list", "health")
    todo("done", "coffee maker", "--at", "2026-10-12")
    todo("done", "coffee maker", "--at", "2026-10-26")
    todo("add", "Take out recycling", "--every", "2w", "--from-due", "--due", "2026-11-09 21:00", "--list", "house")
    todo("add", "Pick up dry cleaning", "--due", "2026-11-11", "--list", "errands", "--notes", "Ticket #4471, two shirts and the grey suit.")
    todo("add", "Replace HVAC filter", "--every", "3m", "--due", "2026-08-10", "--list", "house")
    todo("done", "HVAC", "--at", "2026-08-12")
    todo("add", "Water the plants", "--every", "1w", "--due", "2026-11-05", "--list", "house")
    todo("done", "Water the plants", "--at", "2026-11-05")
    todo("add", "Mail Mom's birthday card", "--due", "2026-11-13", "--list", "family")
    todo("add", "Things to polish", "--list", "projects", "--notes", "Small annoyances around the house, whenever there is a free hour.")
    for s in ("The widgets", "Squeaky hinge on the office door", "Re-caulk the kitchen backsplash"):
        todo("add", s, "--parent", "Things to polish")
    todo("add", "Get winter tires put on", "--due", "2026-11-28", "--list", "errands", "--tag", "car")
    todo("add", "Look into a standing desk mat", "--priority", "low")
    todo("add", "House insurance quotes: compare the three and pick", "--priority", "high",
         "--notes", "Three quotes in the inbox; pick by the 15th.")
    todo("add", "Order printer paper")
    todo("add", "Sharpen kitchen knives", "--every", "3m", "--due", "2026-08-21", "--list", "house")
    todo("done", "Sharpen kitchen knives", "--at", "2026-08-21")
    todo("add", "Return library books", "--due", "2026-11-08", "--list", "errands")
    todo("snooze", "Return library books", "2026-11-14")
    # The job health poller has run just now (without this Today shows its "poller has not run" strip).
    import datetime as _dt
    jobs = Path(env["MAGICTODO_STATE"]) / "jobs"
    jobs.mkdir(parents=True, exist_ok=True)
    (jobs / "health.json").write_text(json.dumps({"time": _dt.datetime.now().astimezone().isoformat(timespec="seconds"), "jobs": [], "deps": {}}))
    # The housekeeper's chores (list housekeeper): overdue, but not Alex's, so Today folds them away.
    todo("add", "Clean hallway toilet", "--every", "1w", "--due", "2026-11-07", "--list", "housekeeper")
    todo("add", "Empty small trash cans", "--every", "1w", "--due", "2026-11-08", "--list", "housekeeper")
    # Claude jobs, as todo-dispatch leaves them: finished, handed back, queued.
    todo("add", "Research violin cases under $200", "--list", "projects", "--assign", "claude",
         "--notes", "For the full-size violin. Needs to survive a bus commute.")
    todo("edit", "violin", "--result", VIOLIN.replace("\n\nSTATUS: done", ""), source="claude")
    todo("done", "violin", source="claude")
    todo("add", "Plan the Thanksgiving grocery order", "--list", "family", "--due", "2026-11-20",
         "--notes", "Order from the usual store for delivery on the 25th.")
    todo("edit", "Thanksgiving", "--tag", "needs-alex", "--result", THANKSGIVING, source="claude")
    todo("add", "Draft the menu", "--parent", "Thanksgiving")
    todo("done", "Draft the menu", source="claude")
    todo("add", "Quantities per guest", "--parent", "Thanksgiving")
    todo("add", "Draft a reply to the HOA about the fence stain", "--list", "house", "--assign", "claude",
         "--notes", "They want 'Cedar Naturaltone'. We already bought Semi-Transparent Redwood. Polite, short, ask for an exception.")


def seed_runs(env: dict) -> None:
    """Claude runs as todo-dispatch records them (run records + steps in the database), for the
    Claude screens: a job running now, the finished violin research with its file, and the
    handed-back Thanksgiving order with a session to reply to."""
    import datetime as dt
    import sqlite3
    sys.path.insert(0, str(ROOT))
    from magictodo.store import Store

    data = Path(env["MAGICTODO_DATA"])
    store = Store(data)
    work = Path(env["MAGICTODO_STATE"]) / "work"

    def todo(*args, source="claude"):
        out = subprocess.run([str(ROOT / "bin/todo"), "--json", "--source", source, *args], env=env,
                             capture_output=True, text=True, check=True).stdout
        return json.loads(out) if out.strip() else None

    now = dt.datetime.now().replace(microsecond=0)
    stamp = lambda t: t.isoformat()
    timed: list[tuple[int, dt.datetime]] = []

    def run(tid, title, status, started, model, steps, **extra):
        key, cwd = f"{tid}@new", work / tid
        cwd.mkdir(parents=True, exist_ok=True)
        with store.dispatch_state() as box:
            box["state"]["runs"][key] = {"task": tid, "title": title, "status": "running", "attempts": 1,
                                         "starts": [stamp(started)], "cwd": str(cwd), "unit": "x",
                                         "completed_at_dispatch": None, "model": model,
                                         "session_id": extra.pop("session_id", None)}
        for at, kind, summary, data_, *rest in steps:
            st = store.add_step(tid, key, kind, summary, data_, turn=rest[0] if rest else 0)
            timed.append((st["id"], started + dt.timedelta(seconds=at)))
        with store.dispatch_state() as box:
            box["state"]["runs"][key].update(status=status, **extra)
        return cwd

    # Running: a dentist search, 46 minutes in, 3 of 5 subtasks done, a fetch in progress.
    d = todo("add", "Find a dentist near work that takes Delta Dental PPO", "--list", "health", "--assign", "claude",
             "--tag", "model:sonnet", "--notes", "Near 1 Market St. Saturday hours would be ideal. Check they take new patients.",
             source="cli")
    subs = [todo("add", s, "--parent", d["id"]) for s in (
        "List PPO dentists within 2 miles of work", "Check which take new patients", "Check Saturday hours",
        "Read recent reviews", "Write up the top three")]
    for s in subs[:3]:
        todo("done", s["id"])
    t0 = now - dt.timedelta(minutes=46)
    run(d["id"], d["title"], "running", t0, "sonnet", [
        (0, "start", "Started on sonnet", {"attempt": 1, "model": "sonnet", "cwd": str(work / d["id"])}),
        (9, "text", "I'll split this into five steps and work through them.", {"text": "I'll split this into five steps and work through them."}),
        (14, "tool", f'$ todo add "List PPO dentists within 2 miles of work" --parent {d["id"]}', {"tool": "Bash", "input": "{}", "ok": True, "output": f"added {subs[0]['id']}"}),
        (60, "tool", "Search: Delta Dental PPO dentist near 1 Market St San Francisco", {"tool": "WebSearch", "input": "{}", "ok": True, "output": "10 results"}),
        (300, "tool", "Fetch https://www.deltadentalins.com/find-a-dentist", {"tool": "WebFetch", "input": "{}", "ok": True, "output": "14 offices within 2 miles"}),
        (1300, "tool", f"$ todo done {subs[1]['id']}", {"tool": "Bash", "input": "{}", "ok": True, "output": "done"}),
        (2300, "text", "Bay Smiles and Embarcadero Dental both take new PPO patients. Only Embarcadero opens on Saturdays (9 to 2), so checking reviews for those two before writing them up.",
         {"text": "Bay Smiles and Embarcadero Dental both take new PPO patients. Only Embarcadero opens on Saturdays (9 to 2), so checking reviews for those two before writing them up."}),
        (2700, "tool", "Fetch https://www.yelp.com/biz/embarcadero-dental-sf", {"tool": "WebFetch", "input": "{\"url\": \"https://www.yelp.com/biz/embarcadero-dental-sf\"}"}),
    ], session_id="2c41f0b8-9a77-4e0b-8d1c-5be0a1f3c2aa")

    # Finished: the violin research, with the file it wrote.
    v = [t for t in json.loads(subprocess.run([str(ROOT / "bin/todo"), "--json", "list", "--all"], env=env, capture_output=True, text=True, check=True).stdout)["tasks"]
         if t["title"].startswith("Research violin")][0]
    vs = now - dt.timedelta(hours=3, minutes=12)
    cwd = work / v["id"]
    cwd.mkdir(parents=True, exist_ok=True)
    (cwd / "violin-cases.md").write_text(VIOLIN)
    run(v["id"], v["title"], "done", vs, "opus", [
        (0, "start", "Started on opus", {"attempt": 1, "model": "opus", "cwd": str(cwd)}),
        (12, "tool", "Search: best violin case under $200 commute", {"tool": "WebSearch", "input": "{}", "ok": True, "output": "10 results"}),
        (140, "tool", "Fetch https://www.sweetwater.com/store/search?s=bobelock+1047", {"tool": "WebFetch", "input": "{}", "ok": True, "output": "Bobelock 1047, $189"}),
        (420, "tool", f"Write {cwd}/violin-cases.md", {"tool": "Write", "input": "{}", "file": str(cwd / "violin-cases.md"), "ok": True, "output": "written"}),
        (431, "result", "Violin cases under $200 (4/4, full size)", {"status": "done", "text": VIOLIN.replace("\n\nSTATUS: done", ""), "error": None, "cost_usd": 0.41, "duration_ms": 431000, "turns": 14}),
    ], finished=stamp(vs + dt.timedelta(seconds=431)), api_equiv_usd=0.41, result=VIOLIN[:2000], session_id="7d0e3c11-violin")

    # Handed back: Thanksgiving, with a session Alex's answer continues.
    g = [t for t in json.loads(subprocess.run([str(ROOT / "bin/todo"), "--json", "list", "--all"], env=env, capture_output=True, text=True, check=True).stdout)["tasks"]
         if t["title"].startswith("Plan the Thanksgiving")][0]
    gs = now - dt.timedelta(hours=20)
    run(g["id"], g["title"], "handed_back", gs, "haiku", [
        (0, "start", "Started on haiku", {"attempt": 1, "model": "haiku", "cwd": str(work / g["id"])}),
        (20, "tool", "Write menu.md", {"tool": "Write", "input": "{}", "ok": True, "output": "written"}),
        (35, "result", "Is it 6 or 8 people this year, and does anyone need gluten-free?", {"status": "needs-alex", "text": THANKSGIVING, "error": None, "cost_usd": 0.02, "duration_ms": 35000, "turns": 5}),
    ], finished=stamp(gs + dt.timedelta(seconds=35)), api_equiv_usd=0.02, result=THANKSGIVING, session_id="91b6a2e4-thanksgiving")
    (work / g["id"] / "menu.md").write_text("# Menu\n- Turkey\n- Stuffing\n")

    # A chat (MTD-5t9qlg): it opens as its job's page, a conversation with a pinned composer.
    c = todo("chat", "What would it take to run the dentist search again every spring?", source="cli")
    cs = now - dt.timedelta(minutes=9)
    answer = ("Not much. The search is one Claude job, so a **repeat** on it is enough:\n\n"
              "1. Give the task a yearly repeat (`todo edit <id> --every 1y`).\n2. Leave it assigned to Claude.\n\n"
              "Each spring it comes back due and Claude runs it again.")
    run(c["id"], "What would it take to run the dentist search again every spring?", "done", cs, "sonnet", [
        (0, "start", "Started on sonnet", {"attempt": 1, "model": "sonnet", "cwd": str(work / c["id"])}),
        (6, "tool", "Read README.md", {"tool": "Read", "input": "{}", "ok": True, "output": "ok"}),
        (14, "text", answer, {"text": answer}),
        (15, "result", answer, {"status": "done", "text": answer, "error": None, "cost_usd": 0.03, "duration_ms": 15000, "turns": 2}),
        (120, "message", "And would it keep last year's answer?", {"text": "And would it keep last year's answer?"}),
        (130, "text", "Yes: the notes and files from the earlier run stay on the task.", {"text": "Yes: the notes and files from the earlier run stay on the task."}),
    ], finished=stamp(cs + dt.timedelta(seconds=15)), api_equiv_usd=0.03, session_id="5c0a77de-chat")

    con = sqlite3.connect(store.db_path)   # back-date the steps to when they would have happened
    with con:
        for sid, at in timed:
            con.execute("UPDATE steps SET time = ? WHERE id = ?", (at.astimezone().isoformat(timespec="seconds"), sid))
    con.close()


class Api:
    def __init__(self, base: str, env: dict | None):
        self.base, self.env = base.rstrip("/"), env

    def call(self, method: str, path: str, body: dict | None = None, source: str | None = None):
        req = urllib.request.Request(self.base + "/api" + path, method=method,
                                     data=None if body is None else json.dumps(body).encode(),
                                     headers={"Content-Type": "application/json", **({"X-Todo-Source": source} if source else {})})
        with urllib.request.urlopen(req) as r:
            return json.loads(r.read() or b"null")

    def id(self, title: str) -> str:
        for t in self.call("GET", "/tasks?all=true")["tasks"]:
            if t["title"] == title and not t["archived"]:
                return t["id"]
        raise SystemExit(f"no task {title!r} on {self.base}")


# Pebble projects for the Claude tab (MTD-sdk845): made with the real pb in the temp life/ tree.
PEBBLE = {
    "personal/magic-todo": [
        ("Ask Alex: Keep note title: keep “To-do”, or rename it to “Due”?", "blocked",
         "One decision. The pinned checklist only ever shows what is due now. **“Due”** says that; "
         "**“To-do”** is what Assistant already knows, so voice commands keep working.\n\n"
         "Recommended default: (a) keep “To-do”. Options: (a) keep it, (b) rename to “Due”.\n\n"
         "Reply with a or b."),
        ("Ask Alex: a weekly Claude review of stale tasks?", "blocked",
         "Every Sunday at 10:00 a cheap claude -p run reads the list and the completion history and sends "
         "ONE notification with at most five suggestions, e.g.\n- Toilets: you do it every ~5w, change to 5w?\n"
         "- Fix the gate: 40 days overdue, archive?\n\nIt changes nothing itself.\n\n"
         "Recommended default: (a) yes, as described. Options: (a) yes, (b) no."),
        ("v2: Stop button for a running Claude job", "in_progress", "Read first: README.md 'Claude tasks'."),
        ("Keep mirror: a housekeeper list", "open", "Mirror list 'housekeeper' into the Housekeeper note."),
        ("Watch: Google Assistant voice routes after the Gemini switch", "blocked", "Check again on Dec 1."),
    ],
    "finance/fire-rs": [
        ("Ask Alex: count the Roth conversion ladder in the base case?", "blocked",
         "Including it moves the 95% success age from **47 to 45**. It assumes conversions every year from 2031.\n\n"
         "Recommended: yes, but show the no-ladder case next to it."),
        ("Sensitivity sweep over withdrawal rates", "in_progress", "3.0 to 4.5 % in 0.25 steps; chart in reports/."),
        ("Port the tax tables to 2027", "open", ""),
    ],
}


# A ticket's comments (UI 17b): the newest opens as its brief, older ones are one gist line each.
COMMENTS = {
    "v2: Stop button for a running Claude job": (
        "Backlog worker: started to-do task k3p9 for this ticket. Why now: P2, nothing else in the area.",
        "Stop works from the job page. The process group gets SIGTERM, then SIGKILL after 10 s.\n\n"
        "**Changed:**\n- magictodo/dispatch.py: stop()\n- web2: the Stop button\n\n"
        "**Tested:** a 5-minute sleep job stopped in 0.4 s.",
        "Stop now also works from the row's long-press sheet, and the run is marked stopped, not failed.\n\n"
        "**For you:** nothing; it is live.\n\n"
        "**Next:** the watch's Stop tile waits on the v3 app (MTD-4x1q).\n\n"
        "**Changed:**\n- magictodo/runs.py: a stopped status\n- web2/src/components/RowSheet.tsx: Stop\n"
        "- tests/test_dispatch.py: stop cases\n- README.md: Stop\n\n"
        "**How I checked:** stopped three live jobs from the phone; each showed Stopped within a second.\n\n"
        "**Decisions:** a stopped run keeps its steps and cost; Retry starts a fresh session.",
    ),
}


def seed_pebble(life: Path) -> None:
    sys.path.insert(0, str(ROOT))
    from magictodo.pebble import run_pb
    for rel, tickets in PEBBLE.items():
        d = life / rel
        d.mkdir(parents=True)
        for title, status, desc in tickets:
            tid = run_pb(d, "create", title, *(["--description", desc] if desc else []))["id"]
            if status == "in_progress":
                run_pb(d, "claim", tid)
            elif status != "open":
                run_pb(d, "update", tid, "--status", status)
            for text in COMMENTS.get(title, ()):
                run_pb(d, "comments", "add", tid, text)


def seed_project_work(env: dict, life: Path) -> None:
    """UI 20: Claude's work in a project folder and in no list, which Tasks files under the project's list
    (magic-todo), plus one in a folder no project holds (Inbox)."""
    def todo(*args, source="cli"):
        subprocess.run([str(ROOT / "bin/todo"), "--json", "--source", source, *args], env=env,
                       capture_output=True, text=True, check=True)
    mtd = str(life / "personal" / "magic-todo")
    todo("add", "Calendar: show the week's repeats on the wide view", "--assign", "claude", "--cwd", mtd)
    todo("add", "Widget: tap a row to open the task", "--assign", "claude", "--cwd", mtd)
    todo("done", "Widget: tap a row", source="claude")


STATE_DOC = """## Works now
- Tick chores on the phone, tablet or desktop; every capture is saved at once, exactly as typed.
- Repeats count from the day you finish: toilets done two weeks late are next due three weeks after that day.
- Talk to the list through Google Assistant; give any task to Claude and watch it work.

## Changed lately
- **Nov 19**: one Markdown viewer for notes, results and docs (MTD-aztc61).
- **Nov 18**: the backlog worker starts one Claude task per ready ticket (todo r2rq).
- **Nov 17**: chats get a name after their first turn.

## In flight
- The Stop button for a running Claude job; 3 tickets left.

## Waits on Alex
- Two questions: the Keep note's title, and a weekly review of stale tasks.
"""


def seed_states(env: dict, life: Path) -> None:
    """MTD-r2d57p: a State doc (docs/project-state.md) for magic-todo, so its page opens on it."""
    import datetime as dt
    sys.path.insert(0, str(ROOT))
    from magictodo import projstate
    from magictodo.store import Store
    store = Store(Path(env["MAGICTODO_DATA"]))
    at = (dt.datetime.fromisoformat(TODAY + "T15:00") - dt.timedelta(hours=2)).astimezone().isoformat(timespec="seconds")
    projstate._update(store, life / "personal" / "magic-todo", body=STATE_DOC, updated_at=at, cost=0.031)


def project_page(page: Page, size: str, api: Api) -> None:
    """MTD-r2d57p: a project's page leads with its State, then In flight; tickets and jobs below."""
    page.locator("[data-testid=project-state] [data-testid=md-viewer]").wait_for()
    page.locator("[data-testid=project-inflight]").wait_for()
    page.wait_for_timeout(300)


def seed_files(env: dict, life: Path) -> None:
    """UI 17b: deliverables Claude named with ARTIFACT lines, for the Files view: reports and a page from
    the finished jobs, a nightly job's digest, a link; spread over the last days, newest first."""
    import datetime as dt
    sys.path.insert(0, str(ROOT))
    from magictodo.store import Store
    store = Store(Path(env["MAGICTODO_DATA"]))
    tasks = {t["title"]: i for i, t in store.read().items()}
    tid = lambda word: next(i for t, i in tasks.items() if word in t)
    out = life / "personal" / "reports"
    out.mkdir(parents=True, exist_ok=True)
    files = [   # (hours ago, task, kind, target, label)
        (70, tid("violin"), "file", "personal/reports/violin-cases.md", "Violin cases under $200: three picks"),
        (52, "job:nightly-digest", "file", "personal/reports/digest-2026-11-17.md", "Nightly digest, Nov 17"),
        (30, tid("Thanksgiving"), "file", "personal/reports/thanksgiving-groceries.md", "Thanksgiving grocery list"),
        (29, tid("Thanksgiving"), "url", "https://www.seriouseats.com/turkey-brine-guide", "Brining guide the list follows"),
        (5, "job:nightly-digest", "file", "personal/reports/digest-2026-11-18.md", "Nightly digest, Nov 18"),
        (1, tid("HOA"), "file", "personal/reports/hoa-fence-reply.md", "Reply to the HOA about the fence stain"),
    ]
    now = dt.datetime.now().astimezone().replace(microsecond=0)
    for hours, task, kind, target, label in files:
        if kind == "file":
            (life / target).write_text(f"# {label}\n\nWritten by Claude for the screenshots.\n")
        a = store.add_artifact(task, f"{task}@new", kind, str(life / target) if kind == "file" else target, label)
        with store.write() as c:
            c.execute("UPDATE artifacts SET time = ? WHERE id = ?",
                      ((now - dt.timedelta(hours=hours)).isoformat(), a["id"]))


DOC = """# Design: the one Markdown viewer

Every Markdown text in the app opens in one viewer: notes, Claude results, ticket descriptions,
deliverables and the docs of a project. See the [README](../README.md) and `docs/plan.md`.

## 1. What it shows

- headings, tables, code and task lists
- links between docs, which open here
- an outline once a doc is long, and a **Raw** toggle

| Where | Before | After |
|---|---|---|
| Ticket | plain text | the viewer, Open full |
| Result | folded parts | Open full: every part |
| Deliverable | its own sheet | the same sheet |

## 2. Decisions

- [x] One component, phone to desktop
- [x] Read-only route with path checks
- [ ] The State doc on the project page (next ticket)

```
todo doc magic-todo docs/design.md
```

## 3. Phone

On the phone the outline is a **Contents** fold above the text; on a wider screen it is a column beside it.

## 4. What is left

The project page leads with its State doc; Claude results become summary first.
""" + "\nMore notes. " * 120 + "\n"


def seed_docs(life: Path) -> None:
    """MTD-aztc61: a project's README and a long design doc, for the doc viewer shot."""
    root = life / "personal" / "magic-todo"
    (root / "docs").mkdir(parents=True, exist_ok=True)
    (root / "README.md").write_text("# Magic to-do\n\nThe design is in [docs/design.md](docs/design.md).\n")
    (root / "docs" / "plan.md").write_text("# The v1 plan\n\nWritten for the screenshots.\n")
    (root / "docs" / "design.md").write_text(DOC)


def doc_viewer(page: Page, size: str, api: Api) -> None:
    """MTD-aztc61: a project doc in the one Markdown viewer: outline (a column, or Contents on the phone), table, task list."""
    page.locator("[data-testid=doc-route] table").wait_for()
    page.wait_for_timeout(300)


def files(page: Page, size: str, api: Api) -> None:
    """UI 17b: Files, every deliverable newest first with the task or job it came from."""
    page.locator("[data-testid=file-row]").first.wait_for()
    page.wait_for_timeout(300)


def history_claude(page: Page, size: str, api: Api) -> None:
    """UI 17b: Claude's changes in History; a result written shows its gist line under the row."""
    page.locator("[data-testid=history-detail]").first.wait_for()
    page.wait_for_timeout(300)


def pebble_ask(page: Page, size: str, api: Api) -> None:
    # The ask is an ItemRow (role=row) that opens on a tap of the row itself; it has no button inside.
    page.locator("[data-testid=ask]").first.click()
    # UI 9: a question opens in the detail frame on every layout (a page under 1200 px, the pane from 1200)
    page.locator("[data-testid=ticket-pane]").wait_for()
    page.wait_for_timeout(300)


SELECT_TEXT = """(el, t) => {
  const w = document.createTreeWalker(el, NodeFilter.SHOW_TEXT);
  for (let n = w.nextNode(); n; n = w.nextNode()) {
    const i = n.data.indexOf(t);
    if (i < 0 || !n.parentElement || !n.parentElement.getClientRects().length) continue;   // a folded copy
    const r = document.createRange(); r.setStart(n, i); r.setEnd(n, i + t.length);
    const s = getSelection(); s.removeAllRanges(); s.addRange(r);
    return true;
  }
  return false;
}"""


def _soft_wait(loc) -> None:
    """Wait for `loc`, but shoot anyway when it never comes (a before-shot on a build without it)."""
    try:
        loc.wait_for(timeout=3000)
    except Exception:
        pass


def chat_about_view(page: Page, size: str, api: Api) -> None:
    """UI 15b: Shift+C on a list with nothing chosen: a new chat about the view (name, filter, items shown)."""
    page.evaluate("document.activeElement && document.activeElement.blur()")
    page.keyboard.press("Shift+C")
    _soft_wait(page.get_by_test_id("chat-about-view"))
    page.wait_for_timeout(300)


def chat_about_selection(page: Page, size: str, api: Api) -> None:
    """UI 15b: text selected in a Claude task (what Alex asked); Chat about this sits beside it."""
    page.locator("[data-task-id]").last.evaluate(SELECT_TEXT, "survive a bus commute")
    _soft_wait(page.get_by_test_id("selection-chat"))
    page.wait_for_timeout(200)


def chat_about_ticket(page: Page, size: str, api: Api) -> None:
    """UI 15b: a question open, its Chat about this in the bar and on a selection of its text."""
    pebble_ask(page, size, api)
    page.get_by_test_id("ask-body").evaluate(SELECT_TEXT, "Recommended")
    _soft_wait(page.get_by_test_id("selection-chat"))
    page.wait_for_timeout(200)


def pebble_projects(page: Page, size: str, api: Api) -> None:
    """A project tapped on Pebble's Projects opens its project page (no fold in place any more,
    MTD-lfo80t); its first ticket open there (the detail pane on a desktop, the page on a phone)."""
    page.locator("[data-testid=project-group]").first.click()
    page.locator("[data-testid=ticket]").first.click()
    page.get_by_test_id("ticket-pane").first.wait_for()
    page.wait_for_timeout(300)


def ticket_comments(page: Page, size: str, api: Api) -> None:
    """UI 17b, MTD-cymbmm: a ticket with three comments: the newest leads as its summary card; Details opened shows
    the older two as gist lines."""
    page.locator("[data-testid=project-group]", has_text="magic-todo").first.click()
    page.locator("[data-testid=ticket]", has_text="Stop button").first.click()
    page.locator("[data-testid=summary-card]").wait_for()
    page.locator("[data-testid=details-fold] > summary").click()
    page.locator("[data-testid=pebble-comments]").wait_for()
    page.wait_for_timeout(300)


def task_details(page: Page, size: str, api: Api) -> None:
    """MTD-cymbmm: a finished Claude task's Details opened: what you asked, the rest of the result, the steps."""
    page.locator("[data-testid=details-fold] > summary").click()
    page.locator("[data-testid=conversation]").wait_for()
    page.locator("[data-testid=details-fold]").scroll_into_view_if_needed()
    page.wait_for_timeout(300)


def unseen_after(page: Page, size: str, api: Api):
    """Opening a finished job marks it seen; put the lime dot back for the next shot."""
    tid = api.id("Research violin cases under $200")
    page.wait_for_timeout(300)
    return lambda: api.call("POST", f"/tasks/{tid}/unseen")


LONG_CAPTURE = ("Look at my Lowe's order, I bought the wrong diameter. I needed 3 inch and I think I ordered 4 inch by mistake. "
                "What is their return policy on cut pipe, and can I do the return at the store instead of mailing it? "
                "Also check whether the 3 inch fittings are in stock at the Mountain View store, and if not, where is the closest one. "
                "I would like to fix this over the weekend if at all possible.")


def capture_page(source: str, text: str = LONG_CAPTURE):
    def prep(page: Page, size: str, api: Api):
        """A dictated paragraph captured, opened: its words once, as the title block (MTD-45b7fi); put away after."""
        t = api.call("POST", "/capture", {"text": text}, source=source)
        tid = t["id"] if "title" in t else t["task"]["id"]
        if source == "watch":   # dispatch retitles watch captures: the page quotes what was said
            api.call("PATCH", f"/tasks/{tid}", {"title": "Return the 4 inch pipe fittings to Lowe's"})
        page.evaluate(f"location.hash = location.hash.replace(/\\/t\\/.*$/, '') + '/t/{tid}'")
        page.get_by_test_id("task-page").wait_for()
        page.wait_for_timeout(400)
        return lambda: api.call("POST", f"/tasks/{tid}/archive")
    return prep


def stop_confirm(page: Page, size: str, api: Api) -> None:
    page.get_by_test_id("stop").click()
    page.get_by_test_id("stop-confirm").wait_for()
    page.wait_for_timeout(300)


def capture_box(page: Page, size: str):
    """The capture box: on a phone the centre + opens the sheet (MTD-v1tm1e)."""
    if size == "phone":
        page.get_by_role("button", name="Add", exact=True).click()
    return page.get_by_label("Add a task")


def capture_empty(page: Page, size: str, api: Api) -> None:
    if size == "phone":      # the bottom bar with its centre +, no sheet
        page.get_by_role("button", name="Add", exact=True).wait_for()
    else:
        page.get_by_label("Add a task").wait_for()
    page.wait_for_timeout(250)


def capture_focused(page: Page, size: str, api: Api) -> None:
    capture_box(page, size).click()
    page.wait_for_timeout(350)


def capture_typing(page: Page, size: str, api: Api) -> None:
    box = capture_box(page, size)
    box.click()
    box.fill("Look at my Lowe's order, I bought the wrong diameter. I needed 3 inch, so find out what their return policy is "
             "and whether I can swap it in store.\nThen find a dentist near work that takes Delta Dental PPO and has Saturday hours, "
             "and put the pipe fittings on the list for Saturday. Also remind me to ask Sam about the garage door sensor "
             "and whether the spare key is still under the flowerpot.")
    page.wait_for_timeout(250)


KEYBOARD_OPEN = {"width": 412, "height": 520}   # a Pixel 8 with Gboard up leaves about this much page


def chat_composer(page: Page, size: str, api: Api) -> None:
    """todo rrfw: a new chat's box with the keyboard up and a long message typed: the text has the box's width."""
    page.set_viewport_size(KEYBOARD_OPEN)
    box = page.get_by_label("Reply")
    box.click()
    box.fill("Fix all of that and it should absolutely be able to make a new chat if it needs to improve the tool, "
             "or just use computer use and not even make a tool if it has to")
    page.wait_for_timeout(300)


def capture_sheet_attach(page: Page, size: str, api: Api) -> None:
    """todo rrfw: the new-task sheet with the keyboard up and a photo staged: the attach icons sit left of Add / Claude."""
    page.set_viewport_size(KEYBOARD_OPEN)
    box = capture_box(page, size)
    box.fill("Return the pipe fittings to Lowe's, receipt in the photo")
    page.get_by_test_id("capture-sheet").get_by_test_id("attach-input").set_input_files(files=[{
        "name": "receipt.png", "mimeType": "image/png", "buffer": bytes.fromhex(
            "89504e470d0a1a0a0000000d4948445200000001000000010806000000"
            "1f15c4890000000d49444154789c63f8ffbf1e0005fe02fea7c6a3f80000000049454e44ae426082")}])
    page.get_by_test_id("chat-staged-file").wait_for()
    page.wait_for_timeout(300)


def palette(page: Page, size: str, api: Api) -> None:
    if size == "phone":  # Browse has the commands (UI 12)
        page.get_by_test_id("title-browse").click()
        page.get_by_test_id("browse-commands").click()
    else:
        page.keyboard.press("j")
        page.keyboard.press("Control+k")
    page.get_by_placeholder("Find tasks or type a command…").wait_for()
    page.wait_for_timeout(250)


def line_do(page: Page, size: str, api: Api) -> None:
    """UI 14: `>` typed first in the find line is Do; a value verb ("due") is offered with its keys."""
    if size != "phone":
        page.keyboard.press("j")
    open_find(page)
    page.get_by_test_id("find-input").type(">")
    page.get_by_placeholder("Find tasks or type a command…").type("due")
    page.wait_for_timeout(300)


def line_due(page: Page, size: str, api: Api) -> None:
    """UI 14: the task page's Due chip is the line with the Due date… chip; "fri 5pm" offers this Friday and the next."""
    page.locator("[data-prop=Due]").click()
    page.locator("[data-editor=Due]").wait_for()
    page.get_by_label("When").type("fri 5pm")
    page.get_by_test_id("due-option").first.wait_for()
    page.wait_for_timeout(300)


def line_tags(page: Page, size: str, api: Api) -> None:
    page.locator("[data-prop=Tags]").click()
    page.locator("[data-editor=Tags]").wait_for()
    page.get_by_label("Add tags").type("garden")
    page.wait_for_timeout(300)


def find_go(page: Page, size: str, api: Api) -> None:
    """UI 14: a view's name in the find line is its first result: `rea` Enter opens Ready."""
    open_find(page)
    page.get_by_test_id("find-input").type("rea")
    page.get_by_test_id("find-go").first.wait_for()
    page.wait_for_timeout(300)


def search(page: Page, size: str, api: Api) -> None:
    open_find(page)
    page.get_by_test_id("find-input").fill("dentist")
    page.locator("[data-search-group]").first.wait_for()
    page.wait_for_timeout(300)


def find(page: Page, size: str, api: Api) -> None:
    """UI 13: the line narrows the list ("N of M") and says what lies beyond ("Everywhere: 4 more")."""
    open_find(page)
    page.get_by_test_id("find-input").fill("dentist")
    page.get_by_test_id("find-everywhere").wait_for()
    page.wait_for_timeout(300)


def find_empty(page: Page, size: str, api: Api) -> None:
    """Nothing matches: the text is offered as a task."""
    open_find(page)
    page.get_by_test_id("find-input").fill("zq walrus errand")
    page.get_by_test_id("find-add").wait_for()
    page.wait_for_timeout(300)


def search_regex(page: Page, size: str, api: Api) -> None:
    """Regex mode (todo z83k): the .* button lit, matches marked."""
    open_find(page)
    page.get_by_test_id("find-input").fill("/(dent|clean)\\w*/")
    page.locator("[data-search-group]").first.wait_for()
    page.wait_for_timeout(300)


def open_find(page: Page) -> None:
    """The find line is hidden until Find (or /) opens it (design-declutter)."""
    if not page.get_by_test_id("find-input").is_visible():
        page.get_by_test_id("find-open").click()
    page.get_by_test_id("find-input").wait_for()


def sidebar_more(page: Page, size: str, api: Api) -> None:
    """design-declutter: the sidebar's More fold opened (pins past the first five, History, Activity)."""
    page.get_by_test_id("sidebar-more").click()
    page.get_by_test_id("sidebar-more-pins").wait_for()
    page.wait_for_timeout(300)


def sidebar_folded(page: Page, size: str, api: Api) -> None:
    """design-declutter: `[` folds the sidebar to an icon rail."""
    page.get_by_test_id("sidebar-fold").click()
    page.get_by_test_id("sidebar-folded").wait_for()
    page.wait_for_timeout(300)


def rail_hidden(page: Page, size: str, api: Api) -> None:
    """MTD-7ln4cv: on the tablet `[` (or the rail's top button) hides the rail; a thin strip brings it back."""
    page.get_by_test_id("rail-fold").click()
    page.get_by_test_id("rail-show").wait_for()
    page.wait_for_timeout(300)


def browse_more(page: Page, size: str, api: Api) -> None:
    """MTD-7ln4cv: Browse with its More fold open (the pins past the first five, the other views, the dashboard)."""
    page.get_by_test_id("title-browse").click()
    page.get_by_test_id("browse-more-toggle").click()
    page.get_by_test_id("browse-dash").wait_for()
    page.wait_for_timeout(300)


def detail_hidden(page: Page, size: str, api: Api) -> None:
    """design-declutter: `]` hides the detail pane; a thin strip brings it back."""
    page.get_by_test_id("detail-hide").click()
    page.get_by_test_id("detail-show").wait_for()
    page.wait_for_timeout(300)


def list_hidden(page: Page, size: str, api: Api) -> None:
    """todo hjw1: `\\` (or the button under the pane's hide) puts the list away; the chat takes the width."""
    page.get_by_test_id("list-hide").click()
    page.get_by_test_id("list-show").wait_for()
    page.wait_for_timeout(300)


def filter_sheet(page: Page, size: str, api: Api) -> None:
    """The Filter sheet: real values, Show as and Quick (bottom on the phone, right side wider)."""
    page.get_by_test_id("filter-open").click()
    page.get_by_test_id("filter-sheet").wait_for()
    page.wait_for_timeout(400)


def filter_typo(page: Page, size: str, api: Api) -> None:
    """A mistyped key is a text chip and "0 tasks", not a silent empty list."""
    if size == "phone":
        page.get_by_test_id("filter-open").click()
        page.get_by_label("Filter text").fill("lst:house")
        page.get_by_test_id("filter-sheet-count").filter(has_text="0 tasks").wait_for()
        page.get_by_role("button", name="Show 0 tasks").click()
    else:
        open_find(page)
        page.get_by_test_id("find-input").fill("lst:house")
    page.get_by_test_id("filter-count").filter(has_text="0 of").wait_for()
    page.wait_for_timeout(400)


def filter_complete(page: Page, size: str, api: Api) -> None:
    open_find(page)
    box = page.get_by_test_id("find-input")
    box.click()
    box.fill("list:house due:<2w ")
    page.wait_for_timeout(300)
    box.press_sequentially("#c")
    page.get_by_test_id("filter-suggest").wait_for()
    page.wait_for_timeout(300)


def done_quiet(page: Page, size: str, api: Api):
    """A tick: the row leaves and nothing pops up (the phone buzzes; Undo is in History)."""
    page.get_by_label("Mark done: Clean toilets").first.click()
    tid = api.id("Clean toilets")
    for _ in range(100):
        if api.call("GET", f"/tasks/{tid}")["status"] == "open" and api.call("GET", f"/tasks/{tid}")["due"] != "2026-11-01":
            break
        page.wait_for_timeout(100)
    page.wait_for_timeout(500)
    return lambda: api.call("POST", f"/tasks/{tid}/undo")


def history(page: Page, size: str, api: Api):
    """History after a tick and a Snooze, with the Snooze undone from the screen: newest first,
    Undo on each row, the undone one struck through."""
    page.get_by_label("Mark done: Clean toilets").first.click()
    tid = api.id("Clean toilets")
    for _ in range(100):
        if api.call("GET", f"/tasks/{tid}")["due"] != "2026-11-01":
            break
        page.wait_for_timeout(100)
    api.call("POST", f"/tasks/{api.id('Call dentist to move the cleaning')}/snooze", {"until": "2026-11-14"})
    page.evaluate("location.hash = '#/history'")
    rows = page.locator("[data-testid=history-row]")
    rows.first.wait_for()
    page.locator("[data-testid=history-row]", has_text="Snoozed until").first.get_by_test_id("history-undo").click()
    page.locator("[data-testid=history-row][data-undone]").first.wait_for()
    page.wait_for_timeout(500)
    return lambda: api.call("POST", f"/tasks/{tid}/undo")


def history_failure(page: Page, size: str, api: Api) -> None:
    """A write the server refuses: the red bar above the bottom bar, until dismissed."""
    page.route("**/api/tasks/*/done", lambda r: r.fulfill(status=409, content_type="application/json", body='{"error": "changed since: now due Nov 30"}'))
    page.get_by_label("Mark done: Clean toilets").first.click()
    page.locator("[data-testid=error-bar]").wait_for()
    page.wait_for_timeout(300)


def snooze(page: Page, size: str, api: Api) -> None:
    if size == "desktop":
        page.keyboard.press("j")
        page.keyboard.press("j")
        page.keyboard.press("s")
    else:
        page.get_by_role("button", name="Snooze").first.click()
    page.get_by_text("stays due, comes back late").wait_for()
    page.wait_for_timeout(300)


def edit_repeat(page: Page, size: str, api: Api) -> None:
    page.locator("[data-prop=Repeat]").click()
    page.locator("[data-editor=Repeat]").wait_for()
    page.wait_for_timeout(300)


def edit_due(page: Page, size: str, api: Api) -> None:
    page.locator("[data-prop=Due]").click()
    page.locator("[data-editor=Due]").wait_for()
    page.wait_for_timeout(300)


def swipe(page: Page, size: str, api: Api) -> None:
    """Mid-gesture: one row dragged right (Done), one dragged left (Snooze)."""
    for title, dx in (("Change bed sheets", 130), ("Call dentist to move the cleaning", -120)):
        row = page.locator("[role=row]", has_text=title).first
        box = row.bounding_box()
        assert box
        y = box["y"] + box["height"] / 2
        x0 = box["x"] + box["width"] / 2
        row.evaluate(
            """(el, a) => {
                const ev = (type, x) => el.dispatchEvent(new PointerEvent(type, {bubbles: true, pointerType: 'touch', isPrimary: true, clientX: x, clientY: a.y}));
                ev('pointerdown', a.x0);
                for (let i = 1; i <= 6; i++) ev('pointermove', a.x0 + a.dx * i / 6);
            }""",
            {"x0": x0, "y": y, "dx": dx},
        )
    page.wait_for_timeout(200)


def multiselect(page: Page, size: str, api: Api) -> None:
    page.keyboard.press("j")
    page.keyboard.press(" ")
    page.keyboard.press("Shift+j")
    page.keyboard.press("Shift+j")
    page.wait_for_timeout(200)


def phone_menu(page: Page, size: str, api: Api) -> None:
    page.get_by_label("Menu").click()
    page.get_by_role("menuitem", name="Refresh").wait_for()
    page.wait_for_timeout(250)


def browse(page: Page, size: str, api: Api) -> None:
    """Browse (UI 12, MTD-7ln4cv): the sidebar's order, the first five pins and Projects, then More, Lists, Tags. Phone: the find button; tablet: the rail's Browse button."""
    page.get_by_test_id("title-browse" if size == "phone" else "rail-browse").click()
    page.get_by_test_id("browse").wait_for()
    page.wait_for_timeout(300)


def chord_hint(page: Page, size: str, api: Api) -> None:
    page.keyboard.press("g")
    page.get_by_test_id("chord-hint").wait_for()


def cal_past(page: Page, size: str, api: Api) -> None:
    """The phone week with the week before it opened: what got done on past days, then the Overdue tray and today."""
    page.get_by_test_id("cal-earlier").click()
    page.get_by_test_id("cal-done-row").first.wait_for()
    page.wait_for_timeout(300)


def capture_sheet_chips(page: Page, size: str, api: Api) -> None:
    box = capture_box(page, size)
    box.fill("Call the insurance company about the quote")
    page.get_by_role("button", name="Today", exact=True).last.click()
    page.get_by_test_id("chip-important").click()
    page.wait_for_timeout(300)


def capture_inherit(page: Page, size: str, api: Api) -> None:
    """Add opened from a view: its filing terms come along as chips (UI 16)."""
    box = capture_box(page, size)
    box.focus()
    box.fill("Descale the kettle")
    page.wait_for_timeout(300)


def capture_typed(page: Page, size: str, api: Api) -> None:
    """Typed terms in the app's Add box become chips before sending (UI 16, 7.2)."""
    box = capture_box(page, size)
    box.focus()
    box.press_sequentially("Book the plumber #house due:fri p:high", delay=5)
    page.wait_for_timeout(300)


def priority_editor(page: Page, size: str, api: Api) -> None:
    page.locator("[data-prop=Priority]").click()
    page.locator("[data-editor=Priority]").wait_for()
    page.wait_for_timeout(300)


def priority_key(page: Page, size: str, api: Api):
    """p on the desktop: the line with the cursor row and Priority…, its three values on 1, 2 and 3 (UI 14).
    Escape closes it unchanged."""
    page.keyboard.press("j")
    page.keyboard.press("j")   # Inbox: the Important one is first, so the second row is the plain one
    page.keyboard.press("p")
    page.get_by_placeholder("1, 2 or 3").wait_for()
    page.wait_for_timeout(300)
    return lambda: page.keyboard.press("Escape")


def help_sheet(page: Page, size: str, api: Api) -> None:
    if size == "phone":
        page.get_by_label("Menu").click()
        page.get_by_role("menuitem", name="Gestures").click()
    else:
        page.keyboard.press("?")
    page.locator("[data-testid=help-sheet]").wait_for()
    page.wait_for_timeout(300)


def move_to(page: Page, size: str, api: Api) -> None:
    page.get_by_label("More", exact=True).click()
    page.get_by_role("menuitem", name="Move to…").click()
    page.locator("[cmdk-input]").wait_for()
    page.wait_for_timeout(300)


def drag(page: Page, size: str, api: Api):
    """Mid-drag with the mouse: a subtask of Things to polish carried above another (the drop line)."""
    src = page.locator("[role=row]", has_text="Re-caulk the kitchen backsplash").first
    dst = page.locator("[role=row]", has_text="The widgets").first
    src.scroll_into_view_if_needed()
    page.wait_for_timeout(200)
    a, b = src.bounding_box(), dst.bounding_box()
    page.mouse.move(a["x"] + 220, a["y"] + a["height"] / 2)
    page.mouse.down()
    page.mouse.move(a["x"] + 230, a["y"] + a["height"] / 2 - 10, steps=3)
    page.mouse.move(b["x"] + 300, b["y"] + 5, steps=6)
    page.wait_for_timeout(250)

    def cancel():
        page.keyboard.press("Escape")
        page.mouse.up()
    return cancel


def _hold(page: Page, loc, ms: int = 650, release: bool = True):
    """A real touch press-and-hold on a locator (CDP touch events)."""
    loc.scroll_into_view_if_needed()
    page.wait_for_timeout(200)
    box = loc.bounding_box()
    assert box
    cdp = page.context.new_cdp_session(page)
    cdp.send("Input.dispatchTouchEvent", {"type": "touchStart", "touchPoints": [{"x": box["x"] + box["width"] / 2, "y": box["y"] + box["height"] / 2}]})
    page.wait_for_timeout(ms)
    if release:
        cdp.send("Input.dispatchTouchEvent", {"type": "touchEnd", "touchPoints": []})
        cdp.detach()
        return None
    return cdp


def row_sheet(page: Page, size: str, api: Api) -> None:
    """Long-press a row: the action sheet."""
    _hold(page, page.locator("[role=row]", has_text="Squeaky hinge on the office door").first)
    page.get_by_test_id("row-sheet").wait_for()
    page.wait_for_timeout(400)


def select_mode(page: Page, size: str, api: Api) -> None:
    """Select on a phone: two rows ticked, the bulk bar where the tabs were, a handle on every row."""
    _hold(page, page.locator("[role=row]", has_text="Squeaky hinge on the office door").first)
    page.wait_for_timeout(600)
    page.get_by_test_id("sheet-select").click()
    page.locator("[role=row]", has_text="Re-caulk the kitchen backsplash").first.tap()
    page.wait_for_timeout(500)


def handle_drag(page: Page, size: str, api: Api):
    """Select mode, a handle held and carried above another row (the lime line)."""
    _hold(page, page.locator("[role=row]", has_text="Squeaky hinge on the office door").first)
    page.wait_for_timeout(600)
    page.get_by_test_id("sheet-select").click()
    page.get_by_test_id("drag-handle").first.wait_for()
    # A subtask of Things to polish carried above The widgets (the old "Quantities per guest" row is a
    # Claude task's step, no longer on Tasks; MTD-lfo80t).
    src_row = page.locator("[role=row]", has_text="Re-caulk the kitchen backsplash").first
    src_row.scroll_into_view_if_needed()
    page.wait_for_timeout(200)
    src = src_row.get_by_test_id("drag-handle").bounding_box()
    dst = page.locator("[role=row]", has_text="The widgets").first.bounding_box()
    assert src and dst
    cdp = page.context.new_cdp_session(page)
    x, y = src["x"] + 20, src["y"] + 20
    cdp.send("Input.dispatchTouchEvent", {"type": "touchStart", "touchPoints": [{"x": x, "y": y}]})
    for i in range(1, 9):
        cdp.send("Input.dispatchTouchEvent", {"type": "touchMove", "touchPoints": [{"x": x, "y": y + (dst["y"] + 3 - y) * i / 8}]})
        page.wait_for_timeout(20)
    page.wait_for_timeout(250)

    def cancel():
        cdp.send("Input.dispatchTouchEvent", {"type": "touchCancel", "touchPoints": []})
        cdp.detach()
    return cancel


def subtask_select(page: Page, size: str, api: Api) -> None:
    """A task's subtasks in Select mode: ticks and handles."""
    _hold(page, page.locator("[data-subtask]").first)
    page.wait_for_timeout(600)
    page.get_by_test_id("sheet-select").click()
    page.locator("[data-subtask]").nth(1).locator("button").first.tap()
    page.wait_for_timeout(500)


def swipe_snoozed(page: Page, size: str, api: Api):
    """Swipe left finished: the row gone until tomorrow, the Undo pill naming it (Pick a day is in History)."""
    row = page.locator("[role=row]", has_text="Call dentist to move the cleaning").first
    box = row.bounding_box()
    assert box
    row.evaluate(
        """(el, a) => {
            const ev = (type, x) => el.dispatchEvent(new PointerEvent(type, {bubbles: true, pointerType: 'touch', isPrimary: true, clientX: x, clientY: a.y}));
            ev('pointerdown', a.x0);
            for (let i = 1; i <= 8; i++) ev('pointermove', a.x0 - 170 * i / 8);
            ev('pointerup', a.x0 - 170);
        }""",
        {"x0": box["x"] + box["width"] / 2, "y": box["y"] + box["height"] / 2},
    )
    tid = api.id("Call dentist to move the cleaning")
    try:
        page.get_by_test_id("undo-pill").filter(has_text="Call dentist").wait_for()
        page.wait_for_timeout(500)
    except Exception:
        _unsnooze(page, api, tid)   # a failed scene must not leave it snoozed for swipe and select-handle-drag
        raise
    return lambda: _unsnooze(page, api, tid)


def _unsnooze(page: Page, api: Api, tid: str) -> None:
    """Bring a snoozed task back once its snooze reached the server (the app may still be sending it)."""
    for _ in range(50):
        if api.call("GET", f"/tasks/{tid}").get("hide_until"):
            api.call("POST", f"/tasks/{tid}/unsnooze")
            return
        page.wait_for_timeout(100)


def move_project(page: Page, size: str, api: Api) -> None:
    """UI 20: Move… offers the project lists, each with its folder, beside the plain lists."""
    page.get_by_text("Order printer paper", exact=True).click()
    page.wait_for_timeout(300)
    page.keyboard.press("m")
    page.locator("[role=option][data-folder]").first.wait_for()
    page.wait_for_timeout(300)


def offline(page: Page, size: str, api: Api) -> None:
    page.context.set_offline(True)
    page.locator("[data-testid=offline-bar]").wait_for(timeout=10000)
    page.wait_for_timeout(300)
    return lambda: page.context.set_offline(False)


# name -> (hash, task title for /t/<id> or None, action, sizes)
ALL = ("phone", "tablet", "desktop")
SHOTS: dict[str, tuple[str, str | None, object, tuple[str, ...]]] = {
    "today": ("#/today", None, None, ALL),
    "everything": ("#/all", None, None, ALL),
    "ready": ("#/ready", None, None, ALL),
    "blocked": ("#/blocked", None, None, ALL),
    "recent": ("#/recent", None, None, ALL),
    "catchup": ("#/catchup", None, None, ALL),
    "filter": ("#/all?q=list%3Ahouse+due%3A%3C2w", None, None, ALL),
    "filter-sheet": ("#/all?q=list%3Ahouse", None, filter_sheet, ALL),
    "sidebar-more": ("#/today", None, sidebar_more, ("desktop",)),
    "sidebar-folded": ("#/today", None, sidebar_folded, ("desktop",)),
    "detail-hidden": ("#/today", "Clean toilets", detail_hidden, ("desktop",)),
    "rail-hidden": ("#/today", None, rail_hidden, ("tablet",)),
    "project-list": ("#/all?q=project%3Amagic-todo", None, None, ALL),   # UI 20: project: is list:
    "move-project": ("#/all", None, move_project, ("tablet", "desktop")),
    "filter-typo": ("#/all", None, filter_typo, ALL),
    "filter-complete": ("#/all", None, filter_complete, ("tablet", "desktop")),
    "claude": ("#/claude", None, None, ALL),   # opens on Needs you (the Thanksgiving question)
    "claude-finished": ("#/claude?seg=finished", None, None, ALL),
    "claude-running": ("#/claude?seg=running", None, None, ALL),
    "claude-chats": ("#/chat", None, None, ALL),
    "claude-questions": ("#/claude?seg=questions", None, None, ALL),
    "claude-system": ("#/claude?seg=system", None, None, ALL),
    "task-chore": ("#/today", "Clean toilets", None, ALL),
    "task-capture": ("#/today", None, capture_page("web"), ALL),
    "task-watch": ("#/today", None, capture_page("watch", "return the four inch pipe fittings to lowes"), ALL),
    "task-claude-finished": ("#/claude", "Research violin cases under $200", unseen_after, ALL),
    "task-claude-details": ("#/claude", "Research violin cases under $200", task_details, ALL),
    "task-claude-waiting": ("#/claude", "Plan the Thanksgiving grocery order", None, ALL),
    "task-claude-queued": ("#/claude", "Draft a reply to the HOA about the fence stain", None, ALL),
    "task-claude-running": ("#/claude", "Find a dentist near work that takes Delta Dental PPO", None, ALL),
    "task-claude-stop": ("#/claude", "Find a dentist near work that takes Delta Dental PPO", stop_confirm, ALL),
    "capture-empty": ("#/today", None, capture_empty, ALL),
    "capture-focused": ("#/today", None, capture_focused, ALL),
    "capture-typing": ("#/today", None, capture_typing, ALL),
    "capture-sheet-chips": ("#/all?list=health", None, capture_sheet_chips, ("phone",)),
    "capture-inherit": ("#/all?q=list%3Ahouse+%23cleaning+p%3Ahigh", None, capture_inherit, ALL),
    "capture-typed": ("#/today", None, capture_typed, ALL),
    "capture-sheet-attach": ("#/today", None, capture_sheet_attach, ("phone",)),
    "chat-page": ("#/claude", "What would it take to run the dentist search again every spring?", None, ALL),
    "chat-list-hidden": ("#/claude", "What would it take to run the dentist search again every spring?", list_hidden, ("desktop",)),
    "chat-composer": ("#/chat", None, chat_composer, ("phone",)),
    "chat-about-view": ("#/today", None, chat_about_view, ALL),
    "chat-about-selection": ("#/claude", "Research violin cases under $200", chat_about_selection, ALL),
    "chat-about-ticket": ("#/claude?seg=questions", None, chat_about_ticket, ALL),
    "priority-rows": ("#/all", None, None, ALL),
    "priority-editor": ("#/today", "House insurance quotes: compare the three and pick", priority_editor, ALL),
    "priority-key": ("#/all", None, priority_key, ("desktop",)),
    "phone-menu": ("#/claude", None, phone_menu, ("phone",)),
    "browse": ("#/claude", None, browse, ("phone", "tablet")),
    "browse-more": ("#/claude", None, browse_more, ("phone",)),
    "chord-hint": ("#/today", None, chord_hint, ("desktop",)),
    "settings": ("#/settings", None, None, ALL),
    "pebble-ask": ("#/claude?seg=questions", None, pebble_ask, ALL),
    "pebble-projects": ("#/claude?seg=system", None, pebble_projects, ALL),
    "ticket-comments": ("#/claude?seg=system", None, ticket_comments, ALL),
    "ticket-find": ("#/claude?seg=system&q=stop", None, None, ALL),   # MTD-9w4hc1: the find line on Pebble's projects
    "projects-find": ("#/projects?q=magic", None, None, ALL),   # MTD-i3hy0d: Projects' header Sort, Find, Filter
    "chats-filter": ("#/chat?q=is%3Aany", None, None, ALL),     # MTD-i3hy0d: Chats filtered to archived too
    "files": ("#/files", None, files, ALL),
    "project-page": ("#/claude?project=magic-todo", None, project_page, ALL),   # MTD-r2d57p
    "doc-viewer": ("#/projects?doc=magic-todo%3Adocs%2Fdesign.md", None, doc_viewer, ALL),   # MTD-aztc61
    "history-claude": ("#/history?q=by%3Aclaude", None, history_claude, ALL),
    "palette": ("#/today", None, palette, ALL),
    "line-do": ("#/all", None, line_do, ALL),
    "line-due": ("#/today", "Call dentist to move the cleaning", line_due, ALL),
    "line-tags": ("#/today", "Clean toilets", line_tags, ALL),
    "find-go": ("#/all", None, find_go, ALL),
    "search": ("#/search", None, search, ALL),
    "find": ("#/all", None, find, ALL),
    "find-empty": ("#/all", None, find_empty, ALL),
    "search-regex": ("#/search", None, search_regex, ALL),
    "done-quiet": ("#/today", None, done_quiet, ALL),
    "history": ("#/today", None, history, ALL),
    "history-failure": ("#/today", None, history_failure, ALL),
    "snooze": ("#/today", "Replace coffee maker air filter", snooze, ("phone", "tablet")),
    "snooze-keyboard": ("#/today", None, snooze, ("desktop",)),
    "edit-repeat": ("#/today", "Clean toilets", edit_repeat, ALL),
    "edit-due": ("#/today", "Call dentist to move the cleaning", edit_due, ALL),
    "multiselect": ("#/all", None, multiselect, ("tablet", "desktop")),
    "swipe": ("#/today", None, swipe, ("phone", "tablet")),
    "swipe-snoozed": ("#/today", None, swipe_snoozed, ("phone", "tablet")),
    "row-sheet": ("#/all", None, row_sheet, ("phone", "tablet")),
    "select-mode": ("#/all", None, select_mode, ("phone", "tablet")),
    "select-handle-drag": ("#/all", None, handle_drag, ("phone",)),
    "select-subtasks": ("#/all", "Things to polish", subtask_select, ("phone",)),
    "cal-week": ("#/cal", None, None, ("phone", "tablet")),
    "cal-week-past": ("#/cal", None, cal_past, ("phone", "tablet")),
    "cal-week-wide": ("#/cal", None, None, ("laptop", "desktop")),
    "cal-month": ("#/cal?v=month", None, None, ALL),
    "help": ("#/today", None, help_sheet, ALL),
    "move-to": ("#/all", "Squeaky hinge on the office door", move_to, ALL),
    "drag": ("#/all", None, drag, ("desktop",)),
    "offline": ("#/today", None, offline, ALL),
}


def browser_path() -> str | None:
    shells = sorted((Path.home() / ".cache/ms-playwright").glob(
        "chromium_headless_shell-*/chrome-headless-shell-linux64/chrome-headless-shell"))
    return str(shells[-1]) if shells else None


SEED_ICS = """BEGIN:VCALENDAR
VERSION:2.0
X-WR-CALNAME:Main
BEGIN:VEVENT
UID:pt@shots
DTSTART;TZID=America/Los_Angeles:20261110T150000
DTEND;TZID=America/Los_Angeles:20261110T161500
RRULE:FREQ=WEEKLY;BYDAY=TU,TH
SUMMARY:Physical therapy
END:VEVENT
BEGIN:VEVENT
UID:hk@shots
DTSTART;TZID=America/Los_Angeles:20261112T080000
DTEND;TZID=America/Los_Angeles:20261112T130000
SUMMARY:Housekeeper
END:VEVENT
BEGIN:VEVENT
UID:pay@shots
DTSTART;VALUE=DATE:20261113
DTEND;VALUE=DATE:20261114
SUMMARY:Payday
END:VEVENT
BEGIN:VEVENT
UID:fg@shots
DTSTART;TZID=America/Los_Angeles:20261114T170000
DTEND;TZID=America/Los_Angeles:20261114T190000
SUMMARY:Dinner at Sam's
END:VEVENT
END:VCALENDAR
"""


def seed_calendar(env: dict) -> None:
    """A few Google Calendar events behind the week (MTD-28uk08), through the real refresh with a fake fetch."""
    sys.path.insert(0, str(ROOT))
    import datetime as dt
    from magictodo import calevents
    cfg, state = Path(env["MAGICTODO_CONFIG"]), Path(env["MAGICTODO_STATE"])
    cfg.mkdir(parents=True, exist_ok=True)
    (cfg / calevents.URLS_FILE).write_text("https://calendar.invalid/shots/basic.ics\n")
    calevents.refresh(cfg=cfg, state=state, fetch=lambda url: (200, SEED_ICS.encode()),
                      today=dt.date.fromisoformat(TODAY))


def seeded_server() -> tuple[str, dict, subprocess.Popen]:
    tmp = Path(tempfile.mkdtemp(prefix="mtd-shots-"))
    env = {**os.environ, "MAGICTODO_DATA": str(tmp / "data"), "MAGICTODO_CONFIG": str(tmp / "cfg"),
           "MAGICTODO_STATE": str(tmp / "state"), "MAGICTODO_TODAY": TODAY, "MAGICTODO_LIFE": str(tmp / "life"),
           # Files (UI 17b): artifacts resolve under this life/, not the real one (and drive.py stays off).
           "MAGICTODO_LIFE_ROOT": str(tmp / "life"),
           # Alex's live Claude usage stays out (MTD-3m614h): the week's real reading put an "Ahead of pace"
           # card on Today and pushed rows off the phone screen, so the seed depended on his quota.
           "MAGICTODO_USAGE_ANCHOR": str(tmp / "usage-anchor.json"), "MAGICTODO_USAGE_BAR": str(tmp / "usage-bar"),
           "MAGICTODO_PLAN_LIVE": "0"}
    env.pop("MAGICTODO_SOURCE", None)
    seed(env)
    seed_runs(env)
    seed_pebble(tmp / "life")
    seed_docs(tmp / "life")
    seed_project_work(env, tmp / "life")
    seed_files(env, tmp / "life")
    seed_states(env, tmp / "life")
    seed_calendar(env)
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    proc = subprocess.Popen([str(ROOT / "bin/todo-server"), "--host", "127.0.0.1", "--port", str(port)],
                            env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    for _ in range(100):
        try:
            socket.create_connection(("127.0.0.1", port), timeout=0.1).close()
            break
        except OSError:
            time.sleep(0.1)
    for _ in range(300):   # the Pebble view's first read (pb, in the background)
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/pebble") as r:
            v = json.loads(r.read())
        if not v["loading"] and not v["refreshing"]:
            break
        time.sleep(0.1)
    return f"http://127.0.0.1:{port}/", env, proc


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", help="a running server (default: seed a temp one)")
    ap.add_argument("--out", default=str(ROOT / "docs/design-v2"))
    ap.add_argument("--size", action="append", choices=list(SIZES))
    ap.add_argument("names", nargs="*")
    a = ap.parse_args()
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    names = a.names or list(SHOTS)
    sizes = a.size or [s for s in SIZES if s != "laptop"]
    proc = None
    if a.url:
        url, env = a.url, None
    else:
        url, env, proc = seeded_server()
    api = Api(url, env)
    failed = False
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(executable_path=browser_path())
            for size in sizes:
                for name in names:
                    h, title, action, only = SHOTS[name]
                    if size not in only:
                        continue
                    ctx = browser.new_context(**SIZES[size], color_scheme="dark", reduced_motion="reduce")
                    page = ctx.new_page()
                    errors: list[str] = []
                    page.on("pageerror", lambda e: errors.append(str(e)))
                    page.on("console", lambda m: m.type == "error" and errors.append(m.text))
                    try:
                        if title:
                            h = h.split("?")[0] + f"/t/{api.id(title)}"
                        page.goto(f"{url.rstrip('/')}/?freeze{h}")
                        page.locator("[role=row], [data-testid=task-page], h1").first.wait_for()
                        if h.startswith("#/claude") and not title and "seg=system" not in h:
                            page.locator("[data-testid=view][data-view=claude]").wait_for()
                        if "seg=system" in h:
                            page.locator("[data-testid=projects]").wait_for()
                        if h.endswith("seg=questions"):
                            page.locator("[data-testid=ask]").first.wait_for()
                        page.evaluate("document.fonts.ready")
                        page.wait_for_timeout(400)
                        undo = action(page, size, api) if action else None  # type: ignore[operator]
                        path = out / f"{name}-{size}.png"
                        page.screenshot(path=str(path))
                        if undo:
                            undo()
                        errors = [e for e in errors if "net::ERR_INTERNET_DISCONNECTED" not in e and "Failed to load resource" not in e]
                        failed = failed or bool(errors)
                        print(path.name, "ERRORS: " + "; ".join(errors) if errors else "", flush=True)
                    except Exception as e:  # one broken scene must not lose the rest of the run
                        failed = True
                        print(f"{name}-{size}.png FAILED: {str(e).splitlines()[0]}", flush=True)
                    ctx.close()
            browser.close()
    finally:
        if proc:
            proc.terminate()
            proc.wait(5)
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
