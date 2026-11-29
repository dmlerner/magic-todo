"""todo triage: sort the backlog Alex should have looked at by now (docs/triage.md, todo h87e).

    todo triage [--no-judge] [--dry-run] [--read-someday] [--limit N] [--model M] [--json]

The backlog is every top-level task whose newest finished Claude run Alex has not read (is:unread),
every chat whose newest reply he has not read (is:unread too, todo 4v87) and every task waiting on
him (needs:me). Items with no importance yet go to claude -p (no tools,
one turn, JSON only) in batches; it puts each in one of three tiers with a short reason:
  important  another human or business is involved, money with a clock, health, legal, safety;
  normal     chores, house, personal admin with no outside clock;
  someday    tinkering: Alex's own software and gadget projects, curiosity research, tests.
The tier is written to the task's existing priority field (important = high, someday = low, normal =
unset), source `claude`, so the app's Catch up view (builtin_views.py) shows important first and each
change can be undone with `todo revert`. A priority Alex set or cleared by hand (source web, keep or
ha) is never judged or changed; one a Claude session set is judged again once. Every verdict, normal
ones too, is kept in meta `triage` so nothing is judged twice. `--read-someday` marks the Someday unread results read
(but not ones whose result has a "For you" part, which asks Alex something).
"""

from __future__ import annotations

import datetime as dt
import json
import os

from . import brief, ops, refs, review, runs, views
from .store import Store

MODEL = os.environ.get("MAGICTODO_TRIAGE_MODEL", "sonnet")
BATCH = 60
META_KEY = "triage"
TIERS = ("important", "normal", "someday")
TO_PRIORITY = {"important": "high", "someday": "low", "normal": None}
FROM_PRIORITY = {"high": "important", "low": "someday"}

SYSTEM = """\
You sort Alex's to-do backlog by how much it matters, so he reads what matters first. The backlog
is results of jobs Claude finished for him that he hasn't read yet, replies in chats he started with
Claude that he hasn't read yet (state "chat": judge them by what the conversation is about, the same
way), and tasks waiting on his answer.

Put each item in exactly one tier:
- "important": another human or a business is involved (a reply to send or wait for, a person
  affected, a call, an order, a contractor, a doctor, a landlord, family, friends, dates); money
  with a clock or real stakes (bills, refunds, returns, charges, insurance claims, taxes,
  investments); health and medical; legal or official paperwork; safety in the house.
- "normal": chores, house and garden upkeep, errands and personal admin with no outside clock,
  shopping for himself.
- "someday": tinkering. Alex's own software and gadget projects (the to-do app itself, watch
  faces and watch apps, the piano practice app, home-automation toys, Claude and dispatcher
  tooling, scripts, dashboards, agent tooling), curiosity research with no decision riding on it,
  status checks on those projects, and anything titled "ZZ test".
Tickets of his own projects (titles starting with a code like RENT-, SLEEP-, PULSE-, MTD-, THEM-,
LTL-, and "Re-check blocked tickets: ...") and fixes to his own jobs and scripts are
"someday" even when the project is about money, health, taxes or travel: changing a model or a
script is tinkering. They become "important" only when the result asks Alex to do or decide
something real outside the project: pay, sign, buy, send, reply to or meet a person, or meet a
deadline. A status report where Claude is still waiting on someone else and Alex has nothing to
do is "normal" at most. When unsure between two tiers, pick the more important one.

Answer with JSON only:
{"items": [{"id": "abcd", "tier": "important", "why": "under 12 words"}, ...]}
One entry per item given, ids exactly as given."""


# --- state -------------------------------------------------------------------

def verdicts(store: Store) -> dict:
    """{task id: {"tier", "why", "at", "applied"}} from meta `triage`."""
    with store.write() as conn:
        r = conn.execute("SELECT value FROM meta WHERE key = ?", (META_KEY,)).fetchone()
    return json.loads(r["value"]) if r else {}


def save_verdicts(store: Store, v: dict) -> None:
    with store.write() as conn:
        conn.execute("INSERT INTO meta (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                     (META_KEY, json.dumps(v, ensure_ascii=False)))


HAND = ("web", "keep", "ha")   # Alex's own hands; cli and claude are Claude sessions


def priority_by_hand(store: Store) -> set[str]:
    """Tasks whose priority Alex set or cleared himself (an edit or add from the app, Keep or HA): never triaged."""
    out = set()
    for e in store.events():
        if e.get("source") not in HAND:
            continue
        if e.get("op") == "add" and (e.get("snapshot") or {}).get("priority"):
            out.add(e.get("task"))
        if e.get("op") == "edit":
            for tid, ch in (e.get("changes") or {}).items():
                if "priority" in ch:
                    out.add(tid)
    return out


# --- gathering ---------------------------------------------------------------

def _clip(s: str, n: int) -> str:
    s = " ".join((s or "").split())
    return s if len(s) <= n else s[:n - 1] + "…"


def backlog(store: Store, today: dt.date) -> list[dict]:
    """The items: unread finished Claude results, chats with an unread reply and tasks waiting on Alex,
    newest first. A chat's result is its newest reply (state "chat")."""
    tasks = refs.read(store)   # a hidden task leaves the backlog unless it waits on Alex or failed (F4)
    records = store.runs()
    rs = views.run_states(tasks, records)
    unread = views.select(tasks, today, q="is:unread", runs=rs)
    needs = views.select(tasks, today, q="needs:me", runs=rs)
    finished = {r["task"]: (r.get("run") or {}).get("finished") or "" for r in rs}
    replies = {}   # chat id -> its newest turn's answer (records are oldest first)
    for r in records.values():
        if not r.get("job") and tasks.get(r.get("task"), {}).get("chat") and r.get("result"):
            replies[r["task"]] = r["result"]
    items = []
    for tid in unread | needs:
        t = tasks[tid]
        chat = bool(t.get("chat"))
        b = brief.brief((replies.get(tid) if chat else t.get("assignee_result")) or "")
        items.append({
            "id": tid, "title": t["title"], "state": "needs you" if tid in needs else "chat" if chat else "unread",
            "tags": [g for g in t["tags"] if g != "needs-alex"], "list": t.get("list"),
            "priority": t.get("priority"), "when": finished.get(tid) or t.get("created") or "",
            "gist": b["gist"], "for_you": " ".join(p["text"] for p in b["parts"] if p["kind"] == "you"),
        })
    items.sort(key=lambda i: i["when"], reverse=True)
    return items


# --- judging -----------------------------------------------------------------

def item_line(i: dict) -> str:
    bits = [i["id"], i["state"], _clip(i["title"], 160)]
    if i["tags"]:
        bits.append("tags: " + ", ".join(i["tags"]))
    if i["list"]:
        bits.append("list: " + i["list"])
    if i["gist"]:
        bits.append("result: " + _clip(i["gist"], 200))
    if i["for_you"]:
        bits.append("for Alex: " + _clip(i["for_you"], 200))
    return " | ".join(bits)


def build_prompt(items: list[dict]) -> str:
    return f"{len(items)} items, one per line (id | state | title | ...):\n" + "\n".join(item_line(i) for i in items)


def parse(text: str, ids: set[str]) -> dict:
    """{id: {"tier", "why"}} from Claude's answer; unknown ids and tiers dropped."""
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end < start:
        raise ValueError("no JSON object in the answer")
    out = {}
    for x in json.loads(text[start:end + 1]).get("items") or []:
        if isinstance(x, dict) and x.get("id") in ids and x.get("tier") in TIERS:
            out[x["id"]] = {"tier": x["tier"], "why": _clip(str(x.get("why") or ""), 120)}
    return out


def ask(items: list[dict], model_name: str) -> tuple[dict, list[str]]:
    """Judge items in batches. Returns ({id: verdict}, errors)."""
    got, errors = {}, []
    for k in range(0, len(items), BATCH):
        part = items[k:k + BATCH]
        r = review.run_claude(build_prompt(part), model_name, system=SYSTEM, kind="triage")
        if not r["ok"]:
            errors.append(r["error"] or "claude failed")
            continue
        try:
            got.update(parse(r["text"], {i["id"] for i in part}))
        except ValueError as e:
            errors.append(f"unreadable answer: {e}")
    return got, errors


def tier_of(i: dict, judged: dict) -> str:
    """A verdict not written yet (dry run) wins; else the priority says it."""
    j = judged.get(i["id"])
    return j["tier"] if j else FROM_PRIORITY.get(i["priority"] or "") or "normal"


def triage(store: Store, *, today: dt.date | None = None, judge: bool = True, dry_run: bool = False,
           limit: int | None = None, model_name: str = MODEL, read_someday: bool = False,
           rejudge: bool = False) -> dict:
    """Judge the backlog's new items (rejudge: every item again, after a prompt change), write the tiers,
    and return the backlog sorted important first."""
    td = today or views.today()
    items = backlog(store, td)
    v = verdicts(store)
    hand = priority_by_hand(store)
    todo = [i for i in items if (rejudge or i["id"] not in v) and i["id"] not in hand]
    if limit is not None:
        todo = todo[:limit]
    judged, errors, applied = {}, [], []
    if judge and todo:
        judged, errors = ask(todo, model_name)
        now = dt.datetime.now().astimezone().isoformat(timespec="seconds")
        had = {i["id"]: i["priority"] for i in todo}
        if not dry_run:
            with store.transaction("claude") as txn:   # one transaction: one export, not one per task
                for tid, j in judged.items():
                    p = TO_PRIORITY[j["tier"]]
                    if p != had.get(tid) and tid in txn.tasks:
                        ops.edit(txn, tid, today=td, priority=p)
                        applied.append(tid)
                    v[tid] = {**j, "at": now, "applied": p}
            save_verdicts(store, v)
            items = backlog(store, td)
    marked = []
    if read_someday and not dry_run:
        for i in items:
            if i["state"] in ("unread", "chat") and tier_of(i, judged if dry_run else {}) == "someday" and not i["for_you"]:
                runs.mark_seen(store, i["id"])
                marked.append(i["id"])
        items = [i for i in items if i["id"] not in marked]
    for i in items:
        i["tier"] = tier_of(i, judged if dry_run else {})
        i["why"] = (judged.get(i["id"]) or v.get(i["id"]) or {}).get("why") or ""
    order = {t: n for n, t in enumerate(TIERS)}
    items.sort(key=lambda i: (order[i["tier"]], i["state"] != "needs you", not i["for_you"]))
    counts = {t: sum(1 for i in items if i["tier"] == t) for t in TIERS}
    return {"items": items, "counts": counts, "judged": len(judged), "asked": len(todo) if judge else 0,
            "applied": applied, "marked_read": marked, "errors": errors, "dry_run": dry_run, "model": model_name}


# --- CLI ---------------------------------------------------------------------

def add_parser(sub, common) -> None:
    p = sub.add_parser("triage", help="the backlog to catch up on (unread Claude results, tasks waiting on you), "
                       "important first; new items are judged by Claude (docs/triage.md)")
    p.add_argument("--no-judge", action="store_true", help="only list; ask Claude nothing")
    p.add_argument("--dry-run", action="store_true", help="judge and print, change nothing")
    p.add_argument("--read-someday", action="store_true",
                   help="mark the Someday (tinkering) unread results read, except ones with a For-you part")
    p.add_argument("--rejudge", action="store_true", help="judge every item again (after a prompt change)")
    p.add_argument("--limit", type=int, help="judge at most N new items this run")
    p.add_argument("--model", default=MODEL, help=f"model for judging (default {MODEL})")
    p.add_argument("--all", action="store_true", help="list every Someday item, not just the first few")
    common(p)


SOMEDAY_SHOWN = 10


def lines(r: dict, all_someday: bool = False) -> list[str]:
    c = r["counts"]
    head = f"catch up: {c['important']} important, {c['normal']} normal, {c['someday']} someday"
    if r["asked"]:
        head += f"  (judged {r['judged']} of {r['asked']} new with {r['model']}" + (", dry run" if r["dry_run"] else "") + ")"
    out = [head] + [f"  error: {e}" for e in r["errors"]]
    if r["marked_read"]:
        out.append(f"  marked {len(r['marked_read'])} someday results read")
    for tier in TIERS:
        rows = [i for i in r["items"] if i["tier"] == tier]
        if not rows:
            continue
        out += ["", f"## {tier.capitalize()} ({len(rows)})"]
        shown = rows if tier != "someday" or all_someday else rows[:SOMEDAY_SHOWN]
        for i in shown:
            line = f"  {i['id']}  [{i['state']}] {_clip(i['title'], 90)}"
            if i["why"]:
                line += f"  ({i['why']})"
            out.append(line)
            if i["for_you"] and tier != "someday":
                out.append(f"        for you: {_clip(i['for_you'], 140)}")
        if len(shown) < len(rows):
            out.append(f"  ... {len(rows) - len(shown)} more (--all)")
    return out


def run(args, store: Store) -> int:
    r = triage(store, judge=not args.no_judge, dry_run=args.dry_run, limit=args.limit,
               model_name=args.model, read_someday=args.read_someday, rejudge=args.rejudge)
    if getattr(args, "json", False):
        print(json.dumps(r, indent=1, ensure_ascii=False, default=str))
    else:
        print("\n".join(lines(r, args.all)))
    return 1 if r["errors"] and not r["judged"] and r["asked"] else 0
