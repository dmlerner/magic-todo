"""The self-running Pebble backlog (todo r2rq): ready tickets of every opted-in Pebble project are
worked by Claude without anyone starting them, blocked ones are re-checked, and runs that went
wrong are healed. docs/backlog.md has the why; README "Pebble backlog" the commands.

`todo backlog tick` (the `todo-backlog` timer, every 10 minutes) does, in order:

1. **Reconcile** every claim (a ticket this worker started) with its to-do task:
   - ticket closed (gone from the live tickets): success, claim dropped.
   - task still open and assigned to claude (queued, running, retrying): nothing; but if the
     ticket was closed elsewhere and no run has started yet, the task is archived.
   - the run ended and the session left the ticket open or blocked: its choice, claim dropped.
   - the run ended (done, handed back, failed) and the ticket is still `in_progress`: the failure
     is recorded with what the run said (`failures`); done -> the ticket goes back to open,
     handed back -> blocked with the run's first line as a comment. What happens next is the
     judge's call (step 3): retry, a different approach, split, or drop with a comment. No Ask Alex.
   - Alex stopped the run, or archived or deleted the task: the ticket goes back to open with a
     comment and is not started again for SKIP_DAYS.
2. **Hold** (quota.py): out of usage or past the 90% weekly reserve, nothing starts this tick.
3. **Judge** (backlog_judge.py, todo cpbz): the facts (plan usage %, quota, what is
   running, ready tickets per project with their failures, stale `in_progress` tickets, projects
   due a blocked-ticket review, recent outcomes, spend, what Alex did lately) go to one cheap
   `claude -p` call that decides what to start, retry, split or drop, what to release and which
   projects to review, each with a one-line reason (in the log and `todo backlog`). The numeric
   settings (backlog_per_day, backlog_parallel, backlog_review_days, backlog_stale_h,
   backlog_max_tries) are hints in the facts, not caps. Unchanged facts reuse the last decision for
   an hour. If the call fails, `backlog_judge.fallback` applies the old rules (conservative).
4. **Apply**: a started ticket becomes a to-do task assigned to claude in the project's folder,
   tagged `backlog`, the reason in its notes and in the ticket's comment; the ticket is set
   `in_progress`. The dispatcher (dispatch.py) runs it like any Claude task: max_parallel,
   retries, Stop and Reply in the app, quota.py's gate and runaway pause. A review is a cheap
   Claude task (model:sonnet) that closes obsolete blocked tickets, reopens the ones whose reason
   is gone and comments on the rest. Journey tickets are never closed; Ask Alex ones that only
   ask a preference get their recommended default, the rest stay unless clearly moot.

What stays mechanical: the claims (a ticket is never started twice), the kill switch, projects
Alex set on/off by hand, projects a managed job owns, and quota.py's hard rules.

`backlog` = off (the kill switch) or the pause-all flag (jobpause.py) makes the tick do nothing.

Which projects: `project_modes`. Per project Alex can set on / off / default
(`todo backlog project PATH on|off|default`, kept in ~/.config/magic-todo/backlog.json).
State (claims, tries, failures, the judge's last decision, reviews, launches per day, a short log): ~/.local/share/magic-todo/backlog.json.
"""

from __future__ import annotations

import datetime as dt
import fcntl
import json
import os
import re
from pathlib import Path

from . import actions, backlog_judge, dispatch, jobpause, jobs, pebble, quota, usage
from .model import TodoError
from .nl import state_dir
from .route import config_dir
from .store import PROJECT_ROOT, Store

TAG = "backlog"
SOURCE = "claude"
ACTIVE_DAYS = 14        # a project with a ticket made or closed this recently is on by default
SKIP_DAYS = 7           # a ticket whose run Alex stopped (or whose task he removed) waits this long
LOG_MAX = 60            # entries kept in the state's log
REVIEW_MAX = 25         # tickets in one review (the oldest first; the rest next time)
STALE_SHOWN_H = 24      # in_progress untouched this long is shown to the judge (hint: backlog_stale_h)
REVIEW_SHOWN_H = 24     # a project's blocked tickets are offered for review this long after the last one
MODES = ("on", "review", "off")
# Never worked: Journey checks (standing; comment only) and watch-on-adb tickets (the watch-adb-deploy job's).
# Other Watch tickets are worked once open: a blocked one that the review reopened is ready to act on, and
# one filed open by mistake is set blocked again by its session.
SKIP_RE = re.compile(r"^\s*(?:zz test\s+)?(?:journey\s+j\d+|watch:\s*watch on adb)", re.I)
ZZ_RE = re.compile(r"^\s*zz test\b", re.I)
WHO = "Backlog worker (magic-todo, todo backlog)"
# Parked (MTD-gd1uby): a ticket whose latest comment (the worker's own aside) starts "Parked" waits on a
# condition Alex agreed to ("build nothing more until he uses voice again"). The way to park is status
# blocked + "Parked: ... reopen when ..." (the review reopens it); an open one is skipped all the same.
PARKED_RE = re.compile(r"^\s*parked\b", re.I)
GAVE_UP = "gave up"

# Settings (dispatch.json; `todo settings`, the app's Settings): their defaults and comments are in
# dispatch.DEFAULTS, the backlog_* keys and `backlog`.
KEYS = ("backlog", "backlog_per_day", "backlog_parallel", "backlog_review_days", "backlog_stale_h",
        "backlog_max_tries", "backlog_model")
DEFAULTS = {k: dispatch.DEFAULTS[k] for k in KEYS}
STRONG = "opus"         # what a hard ticket, or a retry after a cheaper model's failed run, is escalated to
CHEAP = ("sonnet", "haiku")


def session_model(cfg: dict, asked: str | None = None, failures: list[dict] | None = None) -> str:
    """The model a ticket session runs on (todo zcm5): `backlog_model` (sonnet by default; "default" = no
    tag, claude's default, Opus), escalated to Opus when the judge asks for it (`asked`) or when an
    earlier run of the ticket failed (on Sonnet, or on Opus already: a retry never steps back down).
    Never lowered below the setting."""
    m = str(cfg.get("backlog_model") or "default").lower()
    if m not in CHEAP:
        return m
    return STRONG if asked == STRONG or failures else m


def model_tags(model: str) -> list[str]:
    return [] if model == "default" or model not in dispatch.MODELS else [f"model:{model}"]


# --- files --------------------------------------------------------------------------------------

def projects_path() -> Path:
    return config_dir() / "backlog.json"


def state_path() -> Path:
    return state_dir() / "backlog.json"


def _read(path: Path) -> dict:
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return {}


def _write(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=1, ensure_ascii=False) + "\n")
    os.replace(tmp, path)


def load_state() -> dict:
    s = _read(state_path())
    for k in ("claims", "tries", "skip", "reviews", "launches", "failures", "judge"):
        s.setdefault(k, {})
    s.setdefault("log", [])
    return s


def overrides() -> dict[str, str]:
    return {str(k): v for k, v in (_read(projects_path()).get("projects") or {}).items() if v in ("on", "off")}


def set_project(path: str, mode: str) -> dict:
    """Alex's choice for one project: on, off, or default (forget the choice)."""
    if mode not in ("on", "off", "default"):
        raise TodoError("mode must be on, off or default")
    p = Path(os.path.expanduser(path))
    p = Path(os.path.normpath(p if p.is_absolute() else pebble.life_root() / p))
    if mode != "default" and not (p / ".pebble").is_dir():
        raise TodoError(f"no .pebble folder in {p}")
    data = _read(projects_path())
    projects = data.setdefault("projects", {})
    if mode == "default":
        projects.pop(str(p), None)
    else:
        projects[str(p)] = mode
    _write(projects_path(), data)
    return {"path": str(p), "mode": mode}


def takes_answers(root: str | Path, cfg: dict | None = None) -> bool:
    """The backlog, not a managed job, follows up Alex's answers to Ask Alex tickets in this project
    (jobtrig.answer_owner asks): magic-todo itself (on by default, whatever jobs live in its folder)
    and projects set on by hand, while the backlog is on. MTD-ry4jdh: the weekly `orphans` scan, whose
    folder is magic-todo, was its "only managed job", got MTD-lzci3z's answer and ended done without
    acting on it; the answer then counted as seen and sat 3 days."""
    if config(cfg)["backlog"] != "on":
        return False
    p = os.path.normpath(str(root))
    return p == os.path.normpath(str(PROJECT_ROOT)) or overrides().get(p) == "on"


def config(cfg: dict | None = None) -> dict:
    cfg = cfg if cfg is not None else dispatch.config()
    return {k: cfg.get(k, v) for k, v in DEFAULTS.items()}


# --- which projects -----------------------------------------------------------------------------

def last_activity(path: str) -> dt.datetime | None:
    """When a ticket was last made or closed in the project (comments and status flips don't
    count: this worker's own claims and reviews make those, and would keep a project awake)."""
    times = [e["time"] for e in pebble.log_events(path) if e["type"] in ("create", "close") and e.get("time")]
    return max(times, default=None)


def job_projects(store: Store) -> dict[str, str]:
    """{project folder: job name} for managed jobs that own a Pebble project (its `tickets`
    folder, else its cwd): the job works those tickets itself. Test jobs (zz-...) don't count."""
    out = {}
    for j in jobs.listing(store):
        if j["name"].startswith("zz"):
            continue
        root = pebble.project_root(j.get("tickets") or j.get("cwd") or "/nonexistent")
        if root is not None:
            out.setdefault(str(root), j["name"])
    return out


def project_mode(p: dict, chosen: dict, owned: dict, now: dt.datetime) -> tuple[bool, str]:
    """(enabled, why) for one project of the Pebble view."""
    path = p["path"]
    if path in chosen:
        return chosen[path] == "on", f"set {chosen[path]} by hand"
    if p.get("hidden"):
        return False, "hidden in the Pebble view"
    if Path(path).resolve() == PROJECT_ROOT.resolve():
        return True, "magic-todo is on by default"
    if path in owned:
        return False, f"job {owned[path]} works this project"
    last = last_activity(path)
    if last is None or now - last > dt.timedelta(days=ACTIVE_DAYS):
        return False, f"dormant: no ticket made or closed in {ACTIVE_DAYS} days"
    return True, f"active: a ticket made or closed in the last {ACTIVE_DAYS} days"


def project_modes(view: dict, store: Store, now: dt.datetime) -> dict[str, dict]:
    chosen, owned = overrides(), job_projects(store)
    out = {}
    for p in view["projects"]:
        on, why = project_mode(p, chosen, owned, now)
        # Dormant is a hint since todo cpbz: the judge may still work such a project (marked dormant).
        out[p["path"]] = {"on": on, "why": why, "chosen": chosen.get(p["path"]), "dormant": why.startswith("dormant")}
    return out


# --- tickets ------------------------------------------------------------------------------------

def is_ready(t: dict, answered: set[str], by_hand: bool) -> bool:
    if t["status"] != "open" or t.get("blocked_by") or t.get("type") == "epic":
        return False
    if SKIP_RE.match(t["title"]):
        return False
    if ZZ_RE.match(t["title"]) and not by_hand:
        return False   # test tickets are worked only in a project set on by hand (a test project)
    if pebble.ASK_RE.match(t["title"]) and t["id"] not in answered:
        return False   # an Ask Alex that is open but not answered is Alex's, not Claude's
    if is_parked(t):
        return False   # parked with Alex's agreement until a condition holds (MTD-gd1uby)
    return True


def last_word(t: dict) -> dict | None:
    """The ticket's latest comment that is not the backlog worker's own bookkeeping, or None."""
    for c in reversed(t.get("comments") or []):
        if not (c.get("text") or "").startswith(WHO):
            return c
    return None


def is_parked(t: dict) -> bool:
    c = last_word(t)
    return bool(c and PARKED_RE.match(c.get("text") or ""))


def is_blocked(t: dict) -> bool:
    return t["status"] == "blocked" or (t["status"] == "open" and bool(t.get("blocked_by")))


def key(path: str, tid: str) -> str:
    return f"{path}#{tid}"


def pb(path: str, *args: str):
    return pebble.run_pb(Path(path), *args)


def comment(path: str, tid: str, text: str) -> None:
    pb(path, "comments", "add", "--", tid, text)


def set_status(path: str, tid: str, status: str, text: str | None = None) -> None:
    if text:
        comment(path, tid, text)
    pb(path, "update", tid, "--status", status)


# --- usage --------------------------------------------------------------------------------------

def daily_cap(cfg: dict) -> tuple[int, str]:
    """The fallback's cap (backlog_judge.fallback; the judge gets it as a hint): (tickets that may start
    today, why). Always backlog_per_day: pace is display-only and never scales it (todo 9f01); the
    only quota holds are quota.py's (out of usage, the 90% reserve, runaway pauses)."""
    return int(cfg["backlog_per_day"]), "backlog_per_day"


# --- prompts ------------------------------------------------------------------------------------

WORK_NOTES = """\
Pebble ticket {tid} of the project in this folder ({rel}), started by the backlog worker
(magic-todo, docs/backlog.md). The ticket is already claimed for you (in_progress).

1. Read it: `pb show {tid}`, and the project's CLAUDE.md (its rules win over these).
2. Do that ticket, and only that ticket: the worker starts the others, one session each.
3. Finished: `pb close {tid}` with a comment saying what was done and where. Commit as the
   project says.
4. Decisions: make them yourself with your recommended default and write each one down (the
   ticket's close comment, the project's docs). Alex asked for that (2026-11-18: "don't ask
   me anything ... only stop for something that truly needs my hands or money"). Only then, or
   where the project's CLAUDE.md says it needs Alex first: file one `Ask Alex: ...` ticket
   (status blocked, one decision, a recommended default), set {tid} to blocked with a comment
   naming it, and end with STATUS: done (the app shows his Ask Alex tickets; don't hand this
   task back too). Waiting on someone else or a date: the same with a `Watch: ...` ticket.
5. Bigger than one session: do a coherent part, file the rest as new tickets, close {tid}.
6. Never leave {tid} in_progress when you finish: closed, open or blocked, each with a comment.
"""

REVIEW_NOTES = """\
Re-check the blocked Pebble tickets of the project in this folder ({rel}), for the backlog
worker (magic-todo, docs/backlog.md). Triage only: don't do the tickets' work.

For each ticket below, `pb show` it and ask: is it obsolete, already answered, done by other
work (look at the code, `sl log`, other tickets), past its date, or is what it waits on gone?
- Obsolete or done: `pb close ID` with a comment saying why.
- Its reason no longer holds (the thing it waited for happened, its blocker is gone): comment
  why, then `pb update ID --status open`, so the backlog worker picks it up.
- `Watch:` tickets: check the thing watched where you can (a date, a reply in Gmail with the
  gmail skill, a web page) and act as above.
- `Watch: watch on adb ...` tickets belong to the watch-adb-deploy job: leave them.
- `Ask Alex:` tickets: one that only asks a preference (design, wording, which option) and gives
  a recommended default: take the default (Alex, 2026-11-18: "don't ask me things, deliver an
  MVP"): close it with a comment `Took the recommended default: <what>`, and reopen the tickets
  it held up. One that truly needs Alex (his hands or phone, money, anything binding or
  irreversible, contacting people, public-internet exposure, or what the project's CLAUDE.md says
  needs him first) stays blocked unless clearly moot (another change made it not matter).
- Tickets the worker {gave_up} on (its comment says so): reopen only if what made those runs fail
  is fixed; otherwise leave them for a session Alex starts.
- `Journey J<n>:` tickets are never closed: comment only.
- Still blocked for the same reason: leave it, no comment (don't add noise).
End with one line per ticket you changed (ID: what you did), then STATUS: done.

Blocked now:
{tickets}
"""


SPLIT_NOTE = """
This run is a SPLIT, decided by the worker's judge (earlier runs did not settle {tid}, or it looks
too big for one session): don't do the whole ticket. File it as smaller tickets (`pb create`, each
one session's work, with `--blocked-by` where order matters), do the first one if there is time,
then close {tid} with a comment naming the new tickets.
"""

CHEAP_NOTE = """
This session runs on {model} to save quota (setting backlog_model, todo zcm5). If the ticket turns out to
need deeper reasoning than you can give it, don't push on blindly: leave {tid} in_progress with a comment
saying what you found and what is hard, and end with STATUS: done. The worker's next run of it goes to Opus.
"""


def work_notes(rel: str, tid: str) -> str:
    return WORK_NOTES.format(rel=rel, tid=tid)


def review_notes(rel: str, tickets: list[dict]) -> str:
    lines = []
    for t in tickets:
        why = f" (after {', '.join(t['blocked_by'])})" if t.get("blocked_by") else ""
        lines.append(f"- {t['id']} [{t['status']}] {t['title']}{why}")
    return REVIEW_NOTES.format(rel=rel, gave_up=GAVE_UP, tickets="\n".join(lines))


# --- the tick -----------------------------------------------------------------------------------

def max_at_once(path: str) -> int:
    """Jobs the project can run at once: its `.todo-parallel.json` max (extra jobs run in Sapling
    shares, share.py), else 1."""
    from . import share
    cfg = share.settings(share.repo_root(path))
    return cfg["max"] if cfg else 1


class Tick:
    """One pass. `dry_run`: decide and report, write nothing (no pb, no tasks, no state)."""

    def __init__(self, store: Store, view: dict, now: dt.datetime, dry_run: bool = False,
                 cfg: dict | None = None, *, judge=None,
                 usage_state: dict | None = None, quota_hold: str | None = "read"):
        self.store, self.view, self.now, self.dry = store, view, now, dry_run
        self.full_cfg = cfg if cfg is not None else dispatch.config()
        self.cfg = config(self.full_cfg)
        self.judge = judge                  # tests: a function facts -> decision dict; None = claude (or fallback)
        self.usage_state = usage_state      # tests: usage.state() stand-in
        self.quota_hold = quota_hold        # tests: quota.managed_hold() stand-in ("read" = ask quota.py)
        self.state = load_state()
        self.tasks = store.read()
        self.done: list[str] = []          # what happened, for the report and the log
        self.live = {p["path"]: {t["id"]: t for t in p["tickets"]} for p in view["projects"]}
        self.projects = {p["path"]: p for p in view["projects"]}

    def note(self, text: str) -> None:
        self.done.append(text)

    def stamp(self) -> str:
        return self.now.isoformat(timespec="seconds")

    # 1. reconcile ---------------------------------------------------------------------------

    def run_state(self, tid: str) -> str:
        """queued | ended | stopped | removed for a claim's task."""
        t = self.tasks.get(tid)
        if t is None or t.get("archived"):
            return "removed"
        if t["status"] == "open" and t.get("assignee") == "claude":
            return "queued"
        runs = self.store.runs(task=tid)
        if runs and list(runs.values())[-1].get("status") == "stopped":
            return "stopped"
        return "ended"

    def reconcile(self) -> None:
        for k, c in list(self.state["claims"].items()):
            path, tid, task = c["path"], c["ticket"], c["task"]
            if path not in self.live or self.projects[path].get("error"):
                continue   # project unreadable now; try again next pass
            ticket = self.live[path].get(tid)
            rs = self.run_state(task)
            if ticket is None:
                if rs == "queued" and not self.store.runs(task=task):
                    self.note(f"{tid}: closed elsewhere before its run started; task {task} archived")
                    if not self.dry:
                        actions.archive(self.store, SOURCE, task)
                elif rs == "queued":
                    continue   # its run is going; it closed the ticket itself, let it finish
                else:
                    self.note(f"{tid}: closed (task {task})")
                self.drop(k, ok=True)
                continue
            if rs == "queued":
                continue
            if rs in ("stopped", "removed"):
                why = "Alex stopped its run" if rs == "stopped" else "its to-do task was archived or deleted"
                self.note(f"{tid}: {why}; back to open, not restarted for {SKIP_DAYS} days")
                if not self.dry:
                    self.state["skip"][k] = (self.now + dt.timedelta(days=SKIP_DAYS)).isoformat(timespec="seconds")
                    if ticket["status"] == "in_progress":
                        set_status(path, tid, "open", f"{WHO}: {why} (task {task}); released. Not started again "
                                                      f"by the worker before {self.state['skip'][k][:10]}.")
                self.drop(k)
                continue
            # The run ended.
            if ticket["status"] != "in_progress":
                self.note(f"{tid}: run ended, session left it {ticket['status']} (task {task})")
                self.drop(k, ok=True)
                continue
            self.failed(k, c, ticket)

    def failed(self, k: str, c: dict, ticket: dict) -> None:
        """The run ended with the ticket still in_progress. A try is counted and kept with what the
        session said; the judge sees that history and decides retry, new approach, split or drop."""
        path, tid, task = c["path"], c["ticket"], c["task"]
        t = self.tasks.get(task) or {}
        done = t.get("status") == "done"
        first = dispatch.first_line(t.get("assignee_result") or "") or "no result recorded"
        tries = int(self.state["tries"].get(k, 0)) + 1
        # the task's model tag as it ended (Alex may have swapped it in the app), else what it started on
        ran_on = (dispatch.model_for(t, {"model": None}) if t.get("tags") is not None else c.get("model")) or "default"
        if not self.dry:
            self.state["tries"][k] = tries
            self.state["failures"].setdefault(k, []).append(
                {"at": self.stamp()[:16], "task": task, "ended": "done, ticket left in_progress" if done else "handed back",
                 "said": first[:200], "model": ran_on})
            self.state["failures"][k] = self.state["failures"][k][-5:]
        if done:
            self.note(f"{tid}: run {task} ended done but left the ticket in_progress; back to open (try {tries})")
            if not self.dry:
                set_status(path, tid, "open", f"{WHO}: the session (task {task}) ended without closing or "
                                              f"blocking this ticket; released ({tries} tries so far; the worker's "
                                              f"judge decides whether to retry). It said: {first}")
        else:
            self.note(f"{tid}: run {task} handed back; blocked for the review (try {tries})")
            if not self.dry:
                set_status(path, tid, "blocked", f"{WHO}: the session (task {task}) handed back without "
                                                 f"settling this ticket: {first}. The blocked-ticket review "
                                                 f"will reopen it when that no longer holds.")
        self.drop(k)

    def give_up(self, path: str, tid: str, why: str) -> None:
        """Drop a ticket that keeps failing: left blocked with a comment, never closed. No Ask Alex
        (Alex, 2026-11-18: "make every call yourself")."""
        k = key(path, tid)
        tries = int(self.state["tries"].get(k, 0))
        last = (self.state["failures"].get(k) or [{}])[-1]
        self.note(f"{tid}: {tries} runs did not settle it; gave up, left blocked: {why}")
        if self.dry:
            return
        set_status(path, tid, "blocked", f"{WHO}: {GAVE_UP} after {tries} runs that left this ticket "
                                         f"in_progress (last task {last.get('task', '?')}: {last.get('said', '?')}). "
                                         f"Why: {why}. Left blocked for a session started by hand; the "
                                         f"blocked-ticket review reopens it only once what made those runs fail is fixed.")
        self.state["tries"].pop(k, None)
        self.state["failures"].pop(k, None)

    def drop(self, k: str, ok: bool = False) -> None:
        if self.dry:
            return
        self.state["claims"].pop(k, None)
        if ok:
            self.state["tries"].pop(k, None)
            self.state["failures"].pop(k, None)

    # 2. stale in_progress -------------------------------------------------------------------

    def stale(self, eligible: set[str]) -> list[dict]:
        """in_progress tickets (not epics) no session of the worker is on, untouched for STALE_SHOWN_H
        hours or more: the judge decides which go back to open (hint: backlog_stale_h)."""
        claimed = {(c["path"], c["ticket"]) for c in self.state["claims"].values()}
        out = []
        for path in eligible:
            for t in self.live.get(path, {}).values():
                if t["status"] != "in_progress" or t.get("type") == "epic" or (path, t["id"]) in claimed:
                    continue
                at = pebble.parse_time(t.get("updated"))
                if at is None or self.now - at < dt.timedelta(hours=STALE_SHOWN_H):
                    continue
                out.append({"ticket": self.tref(path, t["id"]), "title": backlog_judge._short(t["title"]),
                            "hours": int((self.now - at).total_seconds() // 3600)})
        return sorted(out, key=lambda x: -x["hours"])

    def release(self, path: str, tid: str, hours: int, why: str) -> None:
        self.note(f"{tid}: in_progress untouched for {hours} h; released to open ({why})")
        if not self.dry:
            set_status(path, tid, "open", f"{WHO}: in_progress with no change for {hours} hours and no "
                                          f"session of the worker on it; released so it gets worked. {why}")

    # 3. work --------------------------------------------------------------------------------

    def in_flight(self) -> list[dict]:
        return [c for c in self.state["claims"].values() if self.run_state(c["task"]) == "queued"]

    def candidates(self, enabled: dict[str, dict]) -> list[tuple[str, dict]]:
        out = []
        for path, mode in enabled.items():
            p = self.projects[path]
            answered = {a["id"]: a for a in pebble.answered(path)} if any(
                pebble.ASK_RE.match(t["title"]) and t["status"] == "open" for t in p["tickets"]) else {}
            for t in p["tickets"]:
                k = key(path, t["id"])
                if not is_ready(t, set(answered), mode.get("chosen") == "on") or k in self.state["claims"]:
                    continue
                until = self.state["skip"].get(k)
                if until and dt.datetime.fromisoformat(until) > self.now:
                    continue
                # an answered Ask Alex carries Alex's answer: the judge must see it is Claude's work now
                out.append((path, {**t, "answered": answered[t["id"]]} if t["id"] in answered else t))
        return sorted(out, key=lambda x: (x[1]["priority"] if x[1].get("priority") is not None else 9,
                                          x[1].get("created") or "", x[1]["id"]))

    def tref(self, path: str, tid: str) -> str:
        return f"{self.projects[path]['rel']}#{tid}"

    def facts(self, eligible: dict[str, dict], going: list[dict], stale: list[dict], due: list[dict],
              usage_state: dict, quota_state: dict) -> dict:
        by_project: dict[str, list] = {}
        for path, t in self.candidates(eligible):
            k = key(path, t["id"])
            created = pebble.parse_time(t.get("created"))
            by_project.setdefault(path, []).append({
                "key": self.tref(path, t["id"]), "title": t["title"], "priority": t.get("priority"),
                "type": t.get("type"), "age_days": (self.now - created).days if created else None,
                "answered": t.get("answered"), "last_comment": None if t.get("answered") else last_word(t),
                "failures": self.state["failures"].get(k) or ([{"tries": self.state["tries"][k]}]
                                                              if self.state["tries"].get(k) else [])})
        inflight = {}
        for c in going:
            inflight[c["path"]] = inflight.get(c["path"], 0) + 1
        projects = [{"rel": self.projects[path]["rel"], "why_on": m["why"], "dormant": m.get("dormant", False),
                     "in_flight": inflight.get(path, 0), "ready": by_project.get(path, []),
                     "max_at_once": max_at_once(path)}
                    for path, m in eligible.items()]
        projects.sort(key=lambda p: (p.get("dormant", False), p["rel"]))
        runs = self.store.runs()
        running = [{"title": backlog_judge._short(r.get("title") or "", 80), "since": (r.get("starts") or ["?"])[-1][:16]}
                   for r in runs.values() if r.get("status") == "running"]
        today = self.now.date().isoformat()
        cfg = self.cfg
        hints = {"tickets_per_day": int(cfg["backlog_per_day"]), "started_today": int(self.state["launches"].get(today, 0)),
                 "in_flight_at_once": int(cfg["backlog_parallel"]), "review_every_days": float(cfg["backlog_review_days"]),
                 "stale_after_hours": float(cfg["backlog_stale_h"]), "tries_before_giving_up": int(cfg["backlog_max_tries"]),
                 "max_parallel_sessions": int(self.full_cfg.get("max_parallel", 3)),
                 "session_model": str(cfg["backlog_model"] or "default")}
        f = backlog_judge.facts(
            now=self.now, hints=hints, usage=usage_state, quota=quota_state,
            running=running, free_slots=max(0, hints["max_parallel_sessions"] - len(running)),
            projects=projects, stale=stale, review_due=due,
            recent=[f"{x['at'][:16]} {x['text']}" for x in self.state["log"][-15:]],
            spend=((usage_state or {}).get("app") or {}).get("by_project") or [],
            alex=alex_lately(self.tasks, self.now))
        # for the fallback only (never shown to the judge)
        f["_in_flight_other"] = sum(1 for c in going if c["path"] not in eligible)
        f["_busy"] = [self.projects[c["path"]]["rel"] for c in going if c["path"] in self.projects]
        f["_max"] = {p["rel"]: p["max_at_once"] for p in projects}
        f["_dormant"] = [p["rel"] for p in projects if p.get("dormant")]
        return f

    def decide(self, f: dict) -> dict:
        """The judge's decision, a recent one again when nothing changed, or the fallback rules."""
        judge = self.state["judge"]
        sig = backlog_judge.signature(f)
        last = judge.get("at")
        fresh = last and self.now - dt.datetime.fromisoformat(last) < dt.timedelta(minutes=backlog_judge.REUSE_MIN)
        if judge.get("sig") == sig and fresh and judge.get("source") == "judge":
            return {"start": [], "split": [], "drop": [], "release": [], "review": [],
                    "hold": judge.get("hold") or "", "source": "unchanged"}
        shown = {k: v for k, v in f.items() if not k.startswith("_")}
        err = None
        if self.judge is not None or backlog_judge.enabled():
            try:
                d = (self.judge or (lambda x: backlog_judge.ask(x, str(self.full_cfg.get("backlog_judge_model")
                                                                       or backlog_judge.MODEL))))(shown)
                d = backlog_judge.parse(json.dumps(d), shown) if isinstance(d, dict) else d
                d["source"] = "judge"
            except Exception as e:  # noqa: BLE001 - any failure: the conservative default
                err = f"{type(e).__name__}: {e}"[:200]
                d = None
        else:
            d = None
        if d is None:
            cap, _ = daily_cap(self.cfg)
            started = int(self.state["launches"].get(self.now.date().isoformat(), 0))
            g = dict(f)
            g["projects"] = [p for p in f["projects"] if p["project"] not in f["_dormant"]]
            g["review_due"] = [r for r in f["review_due"] if r.get("days_since") is None
                               or r["days_since"] >= float(self.cfg["backlog_review_days"])]
            g["stale"] = [s for s in f["stale"] if s["hours"] >= float(self.cfg["backlog_stale_h"])]
            d = backlog_judge.fallback(g, cap - started, int(self.cfg["backlog_parallel"]), int(self.cfg["backlog_max_tries"]))
            d["source"] = "fallback" + (f" ({err})" if err else "")
        if not self.dry:
            self.state["judge"] = {"at": self.stamp(), "sig": sig, "source": d["source"].split(" ")[0],
                                   "hold": d.get("hold") or "", **({"error": err} if err else {})}
        return d

    def apply(self, d: dict, eligible: dict[str, dict], stale: list[dict]) -> None:
        by_ref = {self.tref(path, t["id"]): (path, t) for path, t in self.candidates(eligible)}
        stale_by = {s["ticket"]: s for s in stale}
        src = "" if d["source"] == "judge" else f" [{d['source'].split(' ')[0]}]"
        for x in d["release"]:
            path, tid = self.split_ref(x["ticket"])
            if path:
                self.release(path, tid, stale_by[x["ticket"]]["hours"], x["why"] + src)
        for x in d["drop"]:
            if x["ticket"] in by_ref:
                path, t = by_ref[x["ticket"]]
                self.give_up(path, t["id"], x["why"] + src)
        for x in d["start"] + [dict(s, split=True) for s in d["split"]]:
            if x["ticket"] in by_ref:
                path, t = by_ref.pop(x["ticket"])
                self.start(path, t, why=x["why"] + src, approach=x.get("approach"), split=bool(x.get("split")),
                           model=x.get("model"))
        for x in d["review"]:
            path = next((p for p in eligible if self.projects[p]["rel"] == x["project"]), None)
            if path:
                self.start_review(path, x["why"] + src)
        if d.get("hold") and d["source"] != "unchanged":
            self.note(f"judge: {d['hold']}{src}")

    def split_ref(self, ref: str) -> tuple[str | None, str]:
        rel, _, tid = ref.rpartition("#")
        path = next((p for p, v in self.projects.items() if v["rel"] == rel), None)
        return path, tid

    def start(self, path: str, t: dict, why: str = "", approach: str | None = None, split: bool = False,
              model: str | None = None) -> None:
        tid, rel = t["id"], self.projects[path]["rel"]
        k = key(path, tid)
        verb = "split" if split else "started" if not self.state["tries"].get(k) else "retried"
        m = session_model(self.cfg, model, self.state["failures"].get(k))
        self.note(f"{tid}: {verb} on {m} ({rel}: {t['title']})" + (f": {why}" if why else ""))
        if self.dry:
            return
        set_status(path, tid, "in_progress")
        notes = work_notes(rel, tid)
        if split:
            notes += SPLIT_NOTE.format(tid=tid)
        if m in CHEAP:
            notes += CHEAP_NOTE.format(model=m, tid=tid)
        if approach:
            notes += f"\nThe worker's judge, after earlier runs did not settle it: {approach}\n"
        try:
            task, _ = actions.add(self.store, SOURCE, {
                "title": f"{tid}: {t['title']}", "notes": notes, "tags": [TAG, *model_tags(m)],
                "assignee": "claude", "assignee_cwd": path})
        except Exception:
            set_status(path, tid, "open")
            raise
        comment(path, tid, f"{WHO}: started to-do task {task['id']} for this ticket (one Claude session on "
                           f"{m}; watch or stop it in the app)." + (f" Why now: {why}" if why else ""))
        self.state["claims"][k] = {"path": path, "ticket": tid, "title": t["title"], "task": task["id"],
                                   "started": self.stamp(), "model": m, **({"why": why} if why else {})}
        today = self.now.date().isoformat()
        self.state["launches"] = {d: n for d, n in self.state["launches"].items() if d >= today}
        self.state["launches"][today] = int(self.state["launches"].get(today, 0)) + 1

    # 4. review ------------------------------------------------------------------------------

    def review_list(self, p: dict) -> list[dict]:
        """What a review looks at: tickets set blocked (Ask Alex, Watch, blocked by hand), and ones
        waiting on another ticket only when that one is itself blocked (a chain waiting in order
        behind open work is fine). Not epics; oldest status change first, at most REVIEW_MAX."""
        tickets = {t["id"]: t for t in p["tickets"]}
        out = []
        for t in p["tickets"]:
            if t.get("type") == "epic":
                continue
            if t["status"] == "blocked" or (t["status"] == "open" and t.get("blocked_by") and all(
                    (tickets.get(b) or {}).get("status") == "blocked" for b in t["blocked_by"])):
                out.append(t)
        return sorted(out, key=lambda t: (t.get("status_changed") or t.get("updated") or "", t["id"]))[:REVIEW_MAX]

    def review_due(self, eligible: dict[str, dict]) -> list[dict]:
        """Projects with blocked tickets not re-checked for REVIEW_SHOWN_H hours, none while a review runs."""
        if any(r.get("task") and self.run_state(r["task"]) == "queued" for r in self.state["reviews"].values()):
            return []
        out = []
        for path in eligible:
            blocked = self.review_list(self.projects[path])
            r = self.state["reviews"].get(path) or {}
            since = (self.now - dt.datetime.fromisoformat(r["at"])) if r.get("at") else None
            if blocked and (since is None or since >= dt.timedelta(hours=REVIEW_SHOWN_H)):
                out.append({"project": self.projects[path]["rel"], "blocked": len(blocked),
                            "days_since": None if since is None else round(since.total_seconds() / 86400, 1),
                            "last_review": r.get("at"),
                            "sample": [backlog_judge._short(t["title"], 70) for t in blocked[:4]]})
        return out

    def start_review(self, path: str, why: str = "") -> None:
        p = self.projects[path]
        blocked = self.review_list(p)
        if not blocked:
            return
        self.note(f"review of {p['rel']}: {len(blocked)} blocked tickets" + (f" ({why})" if why else ""))
        if self.dry:
            return
        task, _ = actions.add(self.store, SOURCE, {
            "title": f"Re-check blocked tickets: {p['rel']}", "notes": review_notes(p["rel"], blocked),
            "tags": [TAG, "model:sonnet", "noreview"], "assignee": "claude", "assignee_cwd": path})
        self.state["reviews"][path] = {"task": task["id"], "at": self.stamp()}

    # ----------------------------------------------------------------------------------------

    def run(self, modes: dict[str, dict]) -> dict:
        mode = self.cfg["backlog"]
        enabled = {path: m for path, m in modes.items() if m["on"] and path in self.live}
        # what the judge may touch: on, plus dormant ones (a hint now, not a rule)
        eligible = {path: m for path, m in modes.items() if (m["on"] or m.get("dormant")) and path in self.live}
        self.reconcile()
        going = self.in_flight()
        info: dict = {"started_today": int(self.state["launches"].get(self.now.date().isoformat(), 0)),
                      "in_flight": len(going), "decided_by": None, "hold": None}
        held = quota.managed_hold(now=self.now) if self.quota_hold == "read" else self.quota_hold
        if held:
            info["hold"] = held
            if self.state.get("quota_noted") != held[:60]:
                self.note(f"quota: {held}")
                if not self.dry:
                    self.state["quota_noted"] = held[:60]
        else:
            self.state.pop("quota_noted", None)
            stale = self.stale(set(eligible))
            due = self.review_due(eligible if mode == "on" else enabled) if mode in ("on", "review") else []
            work = eligible if mode == "on" else {}
            if stale or due or (work and any(True for _ in self.candidates(work))):
                us = self.usage_state if self.usage_state is not None else usage.state()
                f = self.facts(work, going, stale, due, us, quota.brief(us))
                d = self.decide(f)
                info.update(decided_by=d["source"], hold=d.get("hold") or None)
                self.apply(d, eligible, stale)
            info["started_today"] = int(self.state["launches"].get(self.now.date().isoformat(), 0))
        if not self.dry:
            self.state["log"] = (self.state["log"] + [{"at": self.stamp(), "text": x} for x in self.done])[-LOG_MAX:]
            self.state["last_tick"] = self.stamp()
            _write(state_path(), self.state)
        return {"mode": mode, "dry_run": self.dry, "did": self.done, **info}


def alex_lately(tasks: dict, now: dt.datetime, days: float = 2.0, top: int = 12) -> dict:
    """What Alex has been doing: titles of tasks he added or completed lately (not Claude's own)."""
    since = (now - dt.timedelta(days=days)).astimezone().replace(tzinfo=None).isoformat(timespec="minutes")
    mine = [t for t in tasks.values() if TAG not in t["tags"] and not t["title"].startswith(("ZZ test", "Re-check"))]
    added = sorted((t for t in mine if (t.get("created") or "") >= since and t.get("parent") is None),
                   key=lambda t: t["created"], reverse=True)
    done = sorted((t for t in mine if (t.get("completed") or "") >= since and t.get("parent") is None),
                  key=lambda t: t["completed"], reverse=True)
    return {"added": [backlog_judge._short(t["title"], 80) for t in added[:top]],
            "completed": [backlog_judge._short(t["title"], 80) for t in done[:top]]}


def lock():
    """One tick at a time (the timer and a hand-run `todo backlog tick`)."""
    path = state_dir() / "backlog.lock"
    path.parent.mkdir(parents=True, exist_ok=True)
    f = open(path, "w")
    try:
        fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        f.close()
        return None
    return f


def read_view(cached: bool = False) -> dict:
    """The Pebble view of every project, re-read where a .pebble changed (pb calls)."""
    idx = pebble.Pebble(config_dir(), state_dir())
    if not cached or not idx.projects:
        idx.refresh()
    return idx.view(kick=False)


def tick(store: Store | None = None, dry_run: bool = False, *, now: dt.datetime | None = None,
         view: dict | None = None, judge=None,
         usage_state: dict | None = None, quota_hold: str | None = "read") -> dict:
    store = store or Store()
    now = now or dt.datetime.now(dt.timezone.utc)
    cfg = dispatch.config()
    if config(cfg)["backlog"] == "off":
        return {"mode": "off", "dry_run": dry_run, "did": [], "skipped": "backlog=off (the kill switch)"}
    if jobpause.is_paused():
        return {"mode": config(cfg)["backlog"], "dry_run": dry_run, "did": [], "skipped": "all Claude work is paused"}
    held = lock()
    if held is None:
        return {"mode": config(cfg)["backlog"], "dry_run": dry_run, "did": [], "skipped": "another tick is running"}
    try:
        view = view if view is not None else read_view()
        t = Tick(store, view, now, dry_run, cfg, judge=judge, usage_state=usage_state, quota_hold=quota_hold)
        return t.run(project_modes(view, store, now))
    finally:
        held.close()


# --- the read-only status (GET /api/backlog, `todo backlog`) ------------------------------------

def status(store: Store | None = None, *, view: dict | None = None, now: dt.datetime | None = None) -> dict:
    """Settings (hints for the judge), the judge's last decision, every project with whether it is
    worked and why, the claims in flight with their tasks, failures, the next review per project and
    the recent log (each decision with its reason). No pb calls: the Pebble view as last cached."""
    store = store or Store()
    now = now or dt.datetime.now(dt.timezone.utc)
    view = view if view is not None else read_view(cached=True)
    cfg = dispatch.config()
    bc = config(cfg)
    s = load_state()
    tasks = store.read()
    modes = project_modes(view, store, now)
    cap, why = daily_cap(bc)
    projects = []
    for p in view["projects"]:
        m = modes[p["path"]]
        projects.append({"path": p["path"], "rel": p["rel"], "on": m["on"], "why": m["why"], "chosen": m["chosen"],
                         "ready": sum(1 for t in p["tickets"] if is_ready(t, set(), m["chosen"] == "on")),
                         "blocked": sum(1 for t in p["tickets"] if is_blocked(t)),
                         "dormant": bool(m.get("dormant")),
                         "last_review": (s["reviews"].get(p["path"]) or {}).get("at")})
    claims = []
    for c in s["claims"].values():
        t = tasks.get(c["task"]) or {}
        claims.append({**c, "task_title": t.get("title"), "task_status": t.get("status"),
                       "assignee": t.get("assignee")})
    today = now.date().isoformat()
    return {"settings": bc, "cap": cap, "cap_why": why, "started_today": int(s["launches"].get(today, 0)),
            "last_tick": s.get("last_tick"), "judge": s.get("judge"), "claims": claims, "projects": projects,
            "tries": s["tries"], "failures": s.get("failures", {}), "skip": s["skip"], "log": s["log"][-20:]}


def register(app, store: Store) -> None:
    """GET /api/backlog (status), PUT /api/backlog/projects {path, mode: on|off|default}. TodoError
    is a 400 through the server's error mapping."""
    from fastapi import Body

    @app.get("/api/backlog")
    def get_backlog():
        idx = getattr(app.state, "pebble", None)   # the server's own index: no pb call in a request
        return status(store, view=idx.view(kick=False) if idx else None)

    @app.put("/api/backlog/projects")
    def put_backlog_project(body: dict = Body(...)):
        return set_project(str(body.get("path") or ""), str(body.get("mode") or ""))
