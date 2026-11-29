"""todo-review: the weekly Claude review of stale tasks (docs/review.md, MTD-gvddsp).

    todo-review [--dry-run] [--no-notify] [--model M] [--json] [--today YYYY-MM-DD]

Once a week (job `todo-review`, Sunday 10:00) it reads Alex's open tasks and their completion
history from the store, keeps the ones that look stale (repeat intervals that don't match how
often he really does them, chores overdue now, old one-offs nobody touches), and asks claude -p
(no tools at all: it only answers JSON) for at most five suggestions. Each becomes a task in list
`review` whose `review` field says what ticking it does (ops.apply_review: change the interval,
archive, set a new due date, move to Someday); archiving it dismisses it. It changes nothing
itself (Alex chose option (a) on MTD-dtq8he). One push to Alex's phone says what it found.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import statistics
import subprocess
import sys
import tempfile
from pathlib import Path

from . import model, ops
from .dates import add_interval, due_date
from .nl import RUN_PATH, notify
from .refs import APP_URL   # the app's base URL lives in refs.py
from .store import Store, default_data_dir

LIST = "review"
MAX_SUGGESTIONS = 5
MODEL = os.environ.get("MAGICTODO_REVIEW_MODEL", "haiku")   # same picks as sonnet at 1/12 the cost (docs/review.md)
TIMEOUT = 300
DISMISSED_DAYS = 56          # an archived suggestion is not made again for 8 weeks
STALE_ONEOFF_OVERDUE = 14    # a one-off this many days overdue is a candidate
STALE_ONEOFF_AGE = 45        # an undated one-off this old, untouched for STALE_UNTOUCHED, too
STALE_UNTOUCHED = 30
MAX_ONEOFFS = 60
MIN_COMPLETIONS = 3          # a repeating chore with this many completions is judged on its rhythm
STALE_CHORE_OVERDUE = 7      # ... and one overdue this many days (or half its interval) on its lateness
# Tasks other people tick: the review still sees them, labelled, so Claude can say so.
OTHERS = {"housekeeper": "Sam's (housekeeper) chore"}

SYSTEM = """\
You review Alex's personal to-do list once a week and suggest at most five changes that make
it match reality. You only answer with JSON; you change nothing yourself. Alex ticks a
suggestion to apply it or archives it to dismiss it, so each one must be worth his tap.

You get candidate tasks with their history. Each line has: id, title, list, and either
- a repeating chore: set interval, how often it was really done (median days between
  completions), how late each completion was against its due date, days overdue now; or
- a one-off: age in days, days since anyone changed it, days overdue (if dated).

Suggestion ops (exactly these):
- {"op": "every", "task": ID, "every": "5w"}: a repeating chore whose real rhythm differs
  clearly (say 30% or more, over at least 3 completions) from its interval. Round to what a
  person would pick (days up to 2w, else weeks; months for 2m+).
- {"op": "archive", "task": ID}: something long overdue or untouched that looks abandoned.
- {"op": "due", "task": ID, "due": "YYYY-MM-DD"}: overdue but still plausible; a fresh date,
  in the next two weeks.
- {"op": "someday", "task": ID}: a one-off that matters but isn't happening soon (drops its
  due date, marks it Someday). Not for repeating chores.

Rules:
- Pick the five most useful; fewer is fine, none is fine when nothing is stale.
- Never suggest something listed under "already suggested" or "dismissed".
- Medical/coffee maker supplies, bills and anything safety-related: prefer a new due date over archiving.
- Each suggestion has a "title" under 80 characters that names the task and says what ticking
  does, e.g. "Toilets: done every ~5w, not 3w. Change to 5w?" or "Fix the gate: 40 days
  overdue. Archive?", and a "why" (one sentence with the numbers).

Answer with only this JSON object, nothing before or after:
{"suggestions": [{"op": ..., "task": ..., "every"|"due": ..., "title": ..., "why": ...}]}
"""


# --- gathering ---------------------------------------------------------------

def _day(stamp: str | None) -> dt.date | None:
    return due_date(stamp) if stamp else None


def interval_days(every: str) -> int:
    base = dt.date(2026, 1, 1)
    return (add_interval(base, every) - base).days


def history(events: list[dict], tid: str) -> list[dict]:
    """Completions of a task, oldest first: {on, due (what it was due when ticked), late}."""
    undone = ops.undone_ids(events, "undo")
    out = []
    for e in events:
        if e["op"] != "done" or e["task"] != tid or e["id"] in undone:
            continue
        on = dt.date.fromisoformat(e["completed_on"])
        due = (e.get("changes", {}).get(tid, {}).get("due") or [None])[0]
        dd = _day(due)
        out.append({"on": on, "due": dd, "late": (on - dd).days if dd else None})
    return out


def last_touched(events: list[dict]) -> dict[str, str]:
    """Each task's newest event time (any change by anyone)."""
    out: dict[str, str] = {}
    for e in events:
        for tid in {e.get("task"), *e.get("changes", {})}:
            if tid:
                out[tid] = e["time"]
    return out


def own_tasks(tasks: dict, today: dt.date) -> list[dict]:
    """Open tasks that are Alex's (or the housekeeper's) and not snoozed, blocked or suggestions."""
    out = []
    for t in tasks.values():
        if t["status"] != "open" or t["archived"] or t.get("review"):
            continue
        if model.is_claudes(tasks, t["id"]) or (t["list"] or "") == LIST:
            continue
        if t["hide_until"] and t["hide_until"] > today.isoformat():
            continue
        if t.get("blocked_by"):
            continue
        out.append(t)
    return out


def chain_list(tasks: dict, t: dict) -> str | None:
    for x in [t, *model.ancestors(tasks, t["id"])]:
        if x["list"]:
            return x["list"]
    return None


def gather(tasks: dict, events: list[dict], today: dt.date) -> dict:
    """Candidates for the prompt: {"repeating": [...], "oneoffs": [...]}, each a small dict."""
    touched = last_touched(events)
    repeating, oneoffs = [], []
    for t in own_tasks(tasks, today):
        lst = chain_list(tasks, t)
        due = _day(t["due"])
        overdue = (today - due).days if due and due < today else 0
        row = {"id": t["id"], "title": t["title"][:90], "list": lst}
        if lst in OTHERS:
            row["who"] = OTHERS[lst]
        if t["repeat"]:
            h = history(events, t["id"])
            gaps = [(b["on"] - a["on"]).days for a, b in zip(h, h[1:])]
            lates = [x["late"] for x in h[-8:] if x["late"] is not None]
            row.update({
                "every": t["repeat"]["every"], "every_days": interval_days(t["repeat"]["every"]),
                "from": t["repeat"].get("from", "completion"),
                "completions": len(h),
                "median_gap_days": statistics.median(gaps) if gaps else None,
                "recent_gaps": gaps[-6:],
                "late_days": lates,
                "overdue_now": overdue,
            })
            # Worth a look: enough history to judge the interval, or clearly overdue now.
            if len(h) >= MIN_COMPLETIONS or overdue >= max(STALE_CHORE_OVERDUE, row["every_days"] // 2):
                repeating.append(row)
            continue
        created = _day(t["created"]) or today
        age = (today - created).days
        idle = (today - _day(touched.get(t["id"], t["created"]) or created)).days
        if overdue >= STALE_ONEOFF_OVERDUE or (not due and age >= STALE_ONEOFF_AGE and idle >= STALE_UNTOUCHED):
            row.update({"age_days": age, "untouched_days": idle, "overdue_now": overdue})
            if t["priority"]:
                row["priority"] = t["priority"]
            oneoffs.append(row)
    oneoffs.sort(key=lambda r: (-r["overdue_now"], -r["untouched_days"]))
    return {"repeating": repeating, "oneoffs": oneoffs[:MAX_ONEOFFS]}


def past_suggestions(tasks: dict, today: dt.date) -> dict:
    """Open suggestions (their targets are left alone) and ones dismissed lately (not made again)."""
    open_, dismissed = [], []
    cutoff = today - dt.timedelta(days=DISMISSED_DAYS)
    for t in tasks.values():
        r = t.get("review")
        if not r:
            continue
        item = {"op": r.get("op"), "task": r.get("task"), "title": t["title"]}
        if t["archived"]:
            if (_day(t["archived"]) or today) >= cutoff:
                dismissed.append(item)
        elif t["status"] == "open":
            open_.append(item)
    return {"open": open_, "dismissed": dismissed}


def build_prompt(cands: dict, past: dict, today: dt.date) -> str:
    return "\n".join([
        f"Today is {today.isoformat()} ({today.strftime('%A')}).",
        "",
        "Repeating chores:",
        *[json.dumps(r, ensure_ascii=False) for r in cands["repeating"]],
        "",
        "One-offs that look stale:",
        *[json.dumps(r, ensure_ascii=False) for r in cands["oneoffs"]],
        "",
        "Already suggested (still open, leave these tasks alone):",
        *([json.dumps(r, ensure_ascii=False) for r in past["open"]] or ["(none)"]),
        "",
        "Dismissed lately (don't suggest again):",
        *([json.dumps(r, ensure_ascii=False) for r in past["dismissed"]] or ["(none)"]),
    ])


# --- Claude ------------------------------------------------------------------

def claude_command(prompt: str, model_name: str, system: str = SYSTEM) -> list[str]:
    return ["claude", "-p", prompt, "--model", model_name, "--output-format", "json",
            "--system-prompt", system, "--tools", "",
            "--setting-sources", "", "--strict-mcp-config", "--disable-slash-commands",
            "--max-turns", "1"]


def claude_env() -> dict:
    env = {k: v for k, v in os.environ.items() if k != "ANTHROPIC_API_KEY"}  # stay on the Max plan
    tok = Path.home() / ".config/claude/oauth-token"
    if not env.get("CLAUDE_CODE_OAUTH_TOKEN") and tok.exists():
        env["CLAUDE_CODE_OAUTH_TOKEN"] = tok.read_text().strip()
    env["PATH"] = f"{env.get('PATH') or RUN_PATH}:{RUN_PATH}"
    return env


def run_claude(prompt: str, model_name: str, *, system: str = SYSTEM, kind: str = "review") -> dict:
    """{ok, text, cost, error}: one tool-less turn. Recorded in metrics as `kind` (todo triage uses it too)."""
    from . import metrics
    started, used = metrics.now(), metrics.used7d()
    with tempfile.TemporaryDirectory(prefix=f"todo-{kind}-") as cwd:   # nothing to read there
        try:
            p = subprocess.run(claude_command(prompt, model_name, system), cwd=cwd, env=claude_env(),
                               capture_output=True, text=True, timeout=TIMEOUT)
        except subprocess.TimeoutExpired:
            metrics.record_call(kind, metrics.Usage(), started=started, ok=False, model=model_name,
                                error=f"timed out after {TIMEOUT}s", prompt=prompt, used_start=used)
            return {"ok": False, "text": "", "error": f"timed out after {TIMEOUT}s"}
    try:
        out = json.loads(p.stdout)
    except ValueError:
        out = {}
    text = str(out.get("result") or "").strip()
    ok = p.returncode == 0 and not out.get("is_error") and bool(text)
    err = None if ok else (out.get("subtype") or p.stderr.strip()[-300:] or f"exit {p.returncode}")
    metrics.record_call(kind, metrics.from_result(out), started=started, rc=p.returncode, ok=ok,
                        model=model_name, error=err, prompt=prompt, used_start=used)
    return {"ok": ok, "text": text, "error": err, "cost": out.get("total_cost_usd")}


def parse_suggestions(text: str) -> list[dict]:
    """The suggestions list from Claude's answer (tolerates a code fence or words around it)."""
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end < start:
        raise ValueError("no JSON object in the answer")
    data = json.loads(text[start:end + 1])
    sug = data.get("suggestions")
    if not isinstance(sug, list):
        raise ValueError("no suggestions list")
    return [s for s in sug if isinstance(s, dict)]


# --- writing -----------------------------------------------------------------

TICK = {
    "every": lambda t, a: f"changes {t['title']!r} to repeat every {a['every']}",
    "archive": lambda t, a: f"archives {t['title']!r}",
    "due": lambda t, a: f"moves {t['title']!r} to {a['due']}",
    "someday": lambda t, a: f"moves {t['title']!r} to Someday and drops its due date",
}


def add_suggestions(store: Store, suggestions: list[dict], cands: dict, past: dict,
                    today: dt.date) -> tuple[list[dict], list[str]]:
    """Validate and add up to MAX_SUGGESTIONS tasks in list `review`. Returns (added, skipped reasons)."""
    allowed = {r["id"] for r in cands["repeating"]} | {r["id"] for r in cands["oneoffs"]}
    taken = {p["task"] for p in past["open"]}
    dismissed = {(p["op"], p["task"]) for p in past["dismissed"]}
    added, skipped = [], []
    with store.transaction("claude") as txn:
        for s in suggestions:
            if len(added) >= MAX_SUGGESTIONS:
                skipped.append(f"over {MAX_SUGGESTIONS}: {s.get('title')!r}")
                continue
            try:
                a = ops.check_review(txn, s, today)
            except (model.TodoError, ValueError) as e:
                skipped.append(f"{s.get('title')!r}: {e}")
                continue
            if a["task"] not in allowed or a["task"] in taken or (a["op"], a["task"]) in dismissed:
                skipped.append(f"{s.get('title')!r}: not a candidate, already suggested or dismissed")
                continue
            target = txn.tasks[a["task"]]
            title = " ".join(str(s.get("title") or "").split())[:100] or f"{target['title']}: {a['op']}?"
            why = " ".join(str(s.get("why") or "").split())
            notes = (f"Tick to apply: it {TICK[a['op']](target, a)} (task {target['id']}). "
                     f"Archive to dismiss.\n\n{why}\n\nWeekly review {today.isoformat()} (todo-review, docs/review.md).")
            t = ops.add(txn, title, list=LIST, notes=notes, today=today, extra={"review": a})
            taken.add(a["task"])
            added.append(t)
    return added, skipped


def message(added: list[dict]) -> str:
    if not added:
        return "Nothing looks stale this week."
    n = len(added)
    lines = [f"{n} suggestion{'s' if n > 1 else ''}: tick to apply, archive to dismiss."]
    lines += [f"• {t['title']}" for t in added]
    return "\n".join(lines)


def review(store: Store, *, today: dt.date | None = None, model_name: str = MODEL, dry_run: bool = False,
           send: bool = True) -> dict:
    today = today or dt.date.today()
    tasks, events = store.read(), store.events()
    cands, past = gather(tasks, events, today), past_suggestions(tasks, today)
    prompt = build_prompt(cands, past, today)
    rec = {"today": today.isoformat(), "model": model_name, "candidates":
           {"repeating": len(cands["repeating"]), "oneoffs": len(cands["oneoffs"])}, "prompt_chars": len(prompt)}
    res = run_claude(prompt, model_name)
    rec["cost"] = res.get("cost")
    if not res["ok"]:
        rec["error"] = f"claude -p failed: {res['error']}"
        return rec
    try:
        sug = parse_suggestions(res["text"])
    except ValueError as e:
        rec.update(error=f"unreadable answer: {e}", answer=res["text"][:2000])
        return rec
    rec["suggested"] = sug
    if dry_run:
        return rec
    added, skipped = add_suggestions(store, sug, cands, past, today)
    rec.update(added=[{"id": t["id"], "title": t["title"], "review": t["review"]} for t in added], skipped=skipped)
    rec["message"] = message(added)
    if send:
        # A search, not one item, so no #/i/ permalink (refs name items and views, not queries).
        rec["notify_error"] = notify(rec["message"], "Weekly to-do review", tag="todo-review",
                                     url=f"{APP_URL}#/all?q=list%3Areview&in=all")
    return rec


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="todo-review", description=__doc__.split("\n\n")[0])
    ap.add_argument("--dry-run", action="store_true", help="ask Claude, print its suggestions, change nothing")
    ap.add_argument("--no-notify", action="store_true")
    ap.add_argument("--model", default=MODEL)
    ap.add_argument("--today", help="YYYY-MM-DD (tests)")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--prompt", action="store_true", help="print the prompt it would send and stop")
    a = ap.parse_args(argv)
    today = dt.date.fromisoformat(a.today) if a.today else None
    store = Store(default_data_dir())
    if a.prompt:
        td = today or dt.date.today()
        tasks = store.read()
        print(build_prompt(gather(tasks, store.events(), td), past_suggestions(tasks, td), td))
        return 0
    rec = review(store, today=today, model_name=a.model, dry_run=a.dry_run, send=not a.no_notify)
    if a.json:
        print(json.dumps(rec, indent=2, ensure_ascii=False, default=str))
    elif rec.get("error"):
        print(f"todo-review: {rec['error']}", file=sys.stderr)
    elif a.dry_run:
        for s in rec["suggested"]:
            print(f"- {s.get('title')}  [{s.get('op')} {s.get('task')} {s.get('every') or s.get('due') or ''}]  {s.get('why', '')}")
    else:
        print(rec["message"])
        for s in rec.get("skipped", []):
            print(f"  skipped {s}")
    return 1 if rec.get("error") else 0
