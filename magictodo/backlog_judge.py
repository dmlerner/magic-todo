"""The backlog's judge (todo cpbz): instead of fixed limits, a cheap `claude -p` call looks at the
facts on each tick and decides what the backlog worker does now, with a one-line reason for each
decision. docs/backlog.md "The judge".

Alex, 2026-11-18: "we shouldn't have hard limits, it should like ask a claude to think about if
proceeding makes sense. smart system, not hard rules." Stalls are worse than spending: the judge
leans towards proceeding.

The facts (`facts()`): plan usage (usage.py: used % only; pace is display-only, todo 9f01), the quota
owner's state (quota.py), what is
running, every eligible project with its ready tickets (those that failed before carry their
history; an answered Ask Alex carries Alex's answer, MTD-ry4jdh; each carries its latest comment,
MTD-gd1uby), stale in_progress tickets, blocked tickets due a re-check, recent outcomes, this week's
spend per project and what Alex has been doing lately. The old numeric settings
(backlog_per_day, backlog_parallel, backlog_review_days, backlog_stale_h, backlog_max_tries) are
passed as hints, not caps.

The answer (`parse()`): JSON with
  start   [{ticket, why, approach?, model?}]  start a session on a ready ticket (a retry when it
                                       failed before; `approach` is added to the session's notes: a
                                       different approach after failures; model "opus" escalates a
                                       hard ticket past `backlog_model`, todo zcm5)
  split   [{ticket, why, model?}]     start a session that splits the ticket into smaller ones
  drop    [{ticket, why}]             stop retrying a ticket that keeps failing: left blocked with
                                       a comment (never closed; a session Alex starts can still do it)
  release [{ticket, why}]             a stale in_progress ticket goes back to open
  review  [{project, why}]            start a blocked-ticket review in that project
  hold    "one line"                  why nothing (more) starts now, if so
Tickets are named "<project rel>#<id>"; anything not offered in the facts is ignored.

What stays mechanical (never the judge's call): the claims (a ticket is never started twice), the
kill switch (backlog=off, pause-all), projects Alex set on/off by hand, projects a managed job
owns, and quota.py's hard rules (the 90% weekly reserve, runaway pauses).

If the call fails or answers nonsense, `fallback()` decides with the old rules (the conservative
default): `backlog_per_day` a day, `backlog_parallel` in flight with one per project, stale after
`backlog_stale_h`, give up after `backlog_max_tries`, review every `backlog_review_days`.
`MAGICTODO_JUDGE_CLAUDE=0` (the tests) always uses the fallback unless a judge is passed in.
"""

from __future__ import annotations

import datetime as dt
import json
import os
import re

MODEL = "sonnet"          # weighs value and failures over ~100 lines of facts; ~2 cents a call (backlog_judge_model)
KIND = "backlog-judge"    # metrics.db kind
TIMEOUT = 180.0
REUSE_MIN = 60            # unchanged facts: the last decision stands this long before asking again
PER_PROJECT = 8           # ready tickets shown per project (by priority, then age)
TITLE = 110
ANSWER = 300              # chars of Alex's answer shown with an answered Ask Alex
COMMENT = 240             # chars of a ticket's latest comment (MTD-gd1uby)

SYSTEM = """You are the judge of Alex's self-running Pebble backlog. Every 10 minutes you get the
facts as JSON and decide what the backlog worker does now. Answer with ONE JSON object only, no
prose around it:
{"start": [{"ticket": "...", "why": "...", "approach": "optional", "model": "optional: opus"}],
 "split": [{"ticket": "...", "why": "...", "model": "optional: opus"}],
 "drop": [{"ticket": "...", "why": "..."}], "release": [{"ticket": "...", "why": "..."}],
 "review": [{"project": "...", "why": "..."}], "hold": "one line, or empty"}
Each "why" is one short line Alex reads in the log.

How to judge:
- Alex's standing preference: stalls are worse than spending, and he will upgrade the plan when
  needed. Default to proceeding. How fast the week's quota is being used (pace) is never a reason
  to hold or start fewer: quota.py already holds everything at the 90% weekly reserve. Hold back
  only for a concrete reason: the 5-hour window is nearly out, a ticket keeps failing, the work is
  low value or clearly stale, or tickets of one project would collide.
- `hints` are the old fixed limits. They are guidance, not caps: go past them when it makes sense
  (lots of ready high-value work), stay under them when the week's used % is close to the 90% reserve.
- Starting more than `free_slots` only queues them (the dispatcher runs at most max_parallel
  sessions); a modest queue is fine. A project runs up to its `max_at_once` sessions at once (extra
  ones in separate working copies whose commits land when they end); past that they run one after
  another. Fill a project up to `max_at_once` with tickets that don't obviously touch the same
  files; prefer one in flight for a project whose `max_at_once` is 1.
- Prefer higher priority (P0 highest), older, and projects Alex worked on lately. Dormant
  projects (no ticket made or closed in weeks) are fine to work, but less urgent.
- A ticket that failed before (see `failures`): start it again (optionally with a different
  `approach`), `split` it if it looks too big for one session, or `drop` it if it keeps failing for
  a reason a retry won't fix. Never retry the same way more than twice.
- Sessions run on `hints.session_model` (Sonnet by default, to save quota: an Opus session costs
  several times as much). When it is sonnet or haiku, add "model": "opus" to a start or split item
  only for a ticket that looks hard for it: real design or architecture across many files, a subtle
  bug or race that needs deep reasoning, a migration of live data, or a ticket an earlier session
  found hard. Most tickets (docs, tests, UI tweaks, small features, checks) stay on the default; don't
  escalate for priority alone. A retry after a failed sonnet or haiku run goes to Opus by itself
  (each failure carries the `model` it ran on).
- `stale` tickets have been in_progress with no change and no worker session: release them unless
  something suggests someone is on them.
- `review_due` projects have blocked tickets not re-checked for a while: review ones where things
  may have moved.
- Every ticket under `ready` is Claude's work now, whatever its title says. An `Ask Alex:` ticket
  with an `answered` field is one Alex already answered (the field is his answer): it no longer
  needs him; start it soon, ahead of other work of its priority, since he is waiting on the
  follow-through. An open `Watch:` or `Re-check:` ticket is one whose wait is over (a review reopened
  it): start it like any other. Never hold a ready ticket because it "needs Alex or outside input".
- `last_comment` is the ticket's latest comment (not the worker's own). If it parks or defers the
  ticket ("parked", "build nothing more until ...", "wait for ...", "not before ...") and nothing in
  the facts says that condition now holds, don't start it: a parking was agreed with Alex and
  overrides priority and age. A comment that only records progress or a past run is no reason to hold.
- Only name tickets and projects that appear in the facts."""


def _short(s: str, n: int = TITLE) -> str:
    s = " ".join(str(s or "").split())
    return s if len(s) <= n else s[: n - 1] + "…"


def facts(*, now: dt.datetime, hints: dict, usage: dict, quota: dict, running: list[dict], free_slots: int,
          projects: list[dict], stale: list[dict], review_due: list[dict], recent: list[str],
          spend: list[dict], alex: dict) -> dict:
    """The judge's input. `projects`: [{rel, why_on, dormant, in_flight, ready: [ticket dicts with
    key/priority/title/created/tries/failures]}]. Trimmed to stay a cheap call."""
    def ticket(t: dict) -> dict:
        out = {"ticket": t["key"], "title": _short(t["title"]), "priority": t.get("priority"),
               "age_days": t.get("age_days")}
        if t.get("type") and t["type"] != "task":
            out["type"] = t["type"]
        if t.get("failures"):
            out["failures"] = t["failures"][-3:]
        a = t.get("answered")
        if a:   # an Ask Alex Alex answered (MTD-ry4jdh): his answer is in, the rest is Claude's work
            when = a["time"].astimezone().strftime("%Y-%m-%d") if hasattr(a.get("time"), "astimezone") else str(a.get("time"))[:10]
            out["answered"] = _short(f"by Alex {when}: {a.get('answer') or ''}", ANSWER)
        c = t.get("last_comment")
        if c and c.get("text"):   # MTD-gd1uby: a parking or "wait for X" lives only in the comments
            out["last_comment"] = _short(f"{str(c.get('time') or '')[:10]}: {c['text']}", COMMENT)
        return out
    u = usage or {}
    return {
        "now": now.astimezone().isoformat(timespec="minutes"),
        # used % only: pace (status / projected / elapsed) is display-only, not an input (todo 9f01)
        "usage": {k: u.get(k) for k in ("used_pct", "resets")}
                 | {"five_hour": (u.get("five_hour") or {}).get("used_pct"), "plan": (u.get("plan") or {}).get("name")},
        "quota": quota,
        "hints": hints,
        "running": running,
        "free_slots": free_slots,
        "projects": [{"project": p["rel"], "why_on": p["why_on"], **({"dormant": True} if p.get("dormant") else {}),
                      "in_flight": p.get("in_flight", 0), "max_at_once": p.get("max_at_once", 1),
                      "ready_total": len(p["ready"]),
                      "ready": [ticket(t) for t in p["ready"][:PER_PROJECT]]} for p in projects if p["ready"]],
        "stale": stale,
        "review_due": review_due,
        "recent_outcomes": recent[-15:],
        "spend_this_week": spend,
        "alex_lately": alex,
    }


def signature(f: dict) -> str:
    """What makes a new call worthwhile: the tickets offered, in flight, stale and due; not the clock."""
    keep = {k: f[k] for k in ("projects", "stale", "review_due", "running")}
    keep["usage_band"] = int((f["usage"].get("used_pct") or 0) // 5)
    return json.dumps(keep, sort_keys=True, default=str)


def prompt(f: dict) -> str:
    return "Facts:\n" + json.dumps(f, indent=1, ensure_ascii=False, default=str) + "\n\nYour decision (JSON only):"


def ask(f: dict, model: str = MODEL) -> dict:
    """One claude -p call (no tools, one turn; route.ask). Raises RuntimeError / ValueError."""
    from . import route
    got = route.ask(prompt(f), model, KIND, system=SYSTEM, timeout=TIMEOUT)
    return parse(got["text"], f)


def parse(text: str, f: dict) -> dict:
    """The judge's JSON, filtered to tickets and projects offered in the facts. Raises ValueError."""
    m = re.search(r"\{.*\}", text or "", re.S)
    if not m:
        raise ValueError("no JSON object in the answer")
    raw = json.loads(m.group(0))
    if not isinstance(raw, dict):
        raise ValueError("the answer is not an object")
    ready = {t["ticket"] for p in f["projects"] for t in p["ready"]}
    failed = {t["ticket"] for p in f["projects"] for t in p["ready"] if t.get("failures")}
    stale = {s["ticket"] for s in f["stale"]}
    due = {r["project"] for r in f["review_due"]}

    def items(name: str, allowed: set, field: str = "ticket") -> list[dict]:
        out, seen = [], set()
        for x in raw.get(name) or []:
            if not isinstance(x, dict) or x.get(field) not in allowed or x[field] in seen:
                continue
            seen.add(x[field])
            d = {field: x[field], "why": _short(x.get("why") or "", 200)}
            if name == "start" and x.get("approach"):
                d["approach"] = _short(x["approach"], 600)
            if name in ("start", "split") and str(x.get("model") or "").lower() == "opus":
                d["model"] = "opus"   # todo zcm5: escalation only; the setting is never lowered
            out.append(d)
        return out
    start = items("start", ready)
    split = [x for x in items("split", ready) if x["ticket"] not in {s["ticket"] for s in start}]
    taken = {x["ticket"] for x in start + split}
    drop = [x for x in items("drop", failed) if x["ticket"] not in taken]
    return {"start": start, "split": split, "drop": drop, "release": items("release", stale),
            "review": items("review", due, "project"), "hold": _short(raw.get("hold") or "", 200)}


def fallback(f: dict, cap_left: int, parallel: int, max_tries: int) -> dict:
    """The old rules, used when the judge can't answer: start up to the free backlog slots and what is left
    of today's cap, one per project, highest priority first; give up after `max_tries`; release every stale
    ticket offered; review the longest-unreviewed due project."""
    in_flight = sum(p["in_flight"] for p in f["projects"]) + f.get("_in_flight_other", 0)
    slots = min(parallel - in_flight, cap_left)
    cap = f.get("_max") or {}
    load: dict[str, int] = {}   # jobs going (or started now) per project, against its max_at_once
    for rel in f.get("_busy", []):
        load[rel] = load.get(rel, 0) + 1
    for p in f["projects"]:
        load[p["project"]] = max(load.get(p["project"], 0), p["in_flight"])
    start, drop = [], []
    # answered Ask Alex tickets first (Alex is waiting on them), then priority, then oldest
    pool = sorted(((p["project"], t) for p in f["projects"] for t in p["ready"]),
                  key=lambda x: (not x[1].get("answered"), x[1]["priority"] if x[1].get("priority") is not None else 9,
                                 -(x[1].get("age_days") or 0)))
    for rel, t in pool:
        if len(t.get("failures") or []) >= max_tries:
            drop.append({"ticket": t["ticket"], "why": f"fallback rule: {len(t['failures'])} runs did not settle it"})
            continue
        if slots <= 0 or load.get(rel, 0) >= cap.get(rel, 1):
            continue
        start.append({"ticket": t["ticket"], "why": "fallback rule: highest priority ready ticket, a free slot"})
        load[rel] = load.get(rel, 0) + 1
        slots -= 1
    review = sorted(f["review_due"], key=lambda r: (r.get("last_review") or "", r["project"]))[:1]
    return {"start": start, "split": [], "drop": drop,
            "release": [{"ticket": s["ticket"], "why": "fallback rule: stale past backlog_stale_h"} for s in f["stale"]],
            "review": [{"project": r["project"], "why": "fallback rule: longest unreviewed"} for r in review],
            "hold": "" if start or not pool else "fallback rule: no free slot or today's cap is used"}


def enabled() -> bool:
    return os.environ.get("MAGICTODO_JUDGE_CLAUDE", "1") != "0"
