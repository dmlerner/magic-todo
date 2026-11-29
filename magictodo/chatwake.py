"""A chat hears back from the jobs it filed (todo 94rw, docs/chat.md "Hearing back").

A chat never does work itself: it files Claude jobs (`todo add ... --assign claude`). Each such job is
subscribed to the chat that filed it (task field `notify_chat: {"chat": <chat id>, "since": <stamp>}`):
automatically when the `todo` CLI runs inside a chat's session (the runner sets MAGICTODO_CHAT), or by
hand with `--notify-chat <chat>`; `--no-notify-chat` opts out. `todo reply <job>` from a chat subscribes too
(Alex's answer relayed to a job: he hears how it went).

When a subscribed job's run settles (done, or handed back: needs Alex, an Ask Alex, or failed for good),
the poller (`wake`, inside the dispatch state transaction) queues one automatic message on the chat's
session, the way `todo reply` queues Alex's: the job id, its outcome and its result. Every job that
finished since the chat last ran goes into one message (a wake already queued and not started takes the
later ones too), so several at once are one turn. The chat then tells Alex in a line or two, and that
turn is pushed to his phone (dispatch.finish_chat).

A woken turn is a normal chat turn (Alex, 2026-11-18): it may file new jobs and follow them, so a
conversation can carry on doing work in rounds. No special guard: max_parallel, max_attempts and the
weekly usage check limit it like any other work. A job reports to one chat only (`notify_chat` holds one
id), and a reply or `again` from another chat doesn't take over a job a live chat already follows.
A job is told about each settle once (`told` on its run record); once it is done the subscription is
dropped, so a repeating job doesn't wake the chat every cycle. A chat that is archived, completed, erased
or no longer Claude's is skipped (logged, subscription dropped)."""

from __future__ import annotations

import datetime as dt
import os
import secrets

from .model import TodoError, resolve
from .runner import first_line, latest_run, log

FIELD = "notify_chat"
ENV_CHAT = "MAGICTODO_CHAT"        # set in every chat turn's environment: the chat's task id
RESULT_MAX = 1500                  # of each job's result in the message

WAKE_HEAD = ("[Automatic message from the to-do dispatcher, not from Alex: "
             "{n} you filed finished.]")
WAKE_JOB = """
- {id} "{title}": {outcome}.
  Result: {result}"""
WAKE_TAIL = """

Tell Alex here, briefly, how it went: a line or two per job, what he would want to know, any image
the job attached (`{todo} attach` it here to show it). Use `{todo} show <id>` or `{todo} activity <id>`
if the result is unclear. If a job needs him, say what it is asking. Then carry on as the conversation
calls for, as in any turn: file follow-up jobs, reply to a job, or, if the next decision is his, say what
it is and wait for him."""


def now() -> str:
    return dt.datetime.now().isoformat(timespec="seconds")   # naive, like a run's "finished"


# --- subscribing -----------------------------------------------------------------

def check_chat(tasks: dict, cid: str) -> str:
    """The id of a chat that can be told (raises TodoError otherwise)."""
    from . import chat
    t = resolve(tasks, cid)
    if not chat.is_chat(t):
        raise TodoError(f"{t['id']} is not a chat")
    if chat.is_incognito(t):
        raise TodoError("an incognito chat can't follow jobs")
    return t["id"]


def subscribe(txn, tid: str, cid: str | None, runs: dict | None = None) -> bool:
    """Make task `tid` tell chat `cid` when it finishes; None drops the subscription. `runs` (the run
    records): its runs already settled are not news (`seen`). Whether it changed."""
    if cid is None:
        if not txn.tasks[tid].get(FIELD):
            return False
        txn.set(tid, **{FIELD: None})
        return True
    cid = check_chat(txn.tasks, cid)
    if cid == tid:   # a chat doesn't follow itself
        return False
    seen = {k: stamp(r) for k, r in (runs or {}).items()
            if r.get("task") == tid and r.get("status") in ("done", "handed_back")}
    txn.set(tid, **{FIELD: {"chat": cid, "since": now(), **({"seen": seen} if seen else {})}})
    return True


def from_env(explicit: str | None, opt_out: bool, assigning: bool) -> str | None:
    """The chat a CLI write should subscribe its task to: --notify-chat ID, else the chat whose
    session runs the CLI when the task goes to Claude; None with --no-notify-chat."""
    if opt_out:
        return None
    if explicit:
        return explicit
    return current() if assigning else None


def current() -> str | None:
    """The chat whose session runs this process, if any."""
    return os.environ.get(ENV_CHAT) or None


def cli_flags(p, explicit: bool = True) -> None:
    """--no-notify-chat (and with `explicit`, --notify-chat CHAT) on a CLI command that gives a task to Claude."""
    if explicit:
        p.add_argument("--notify-chat", metavar="CHAT",
                       help="tell this chat when it finishes (default inside a chat: that chat)")
    p.add_argument("--no-notify-chat", action="store_true",
                   help="don't tell the chat that runs this command when it finishes")


def follow(store, source: str, tid: str, opt_out: bool = False) -> None:
    """After a CLI command gave `tid` to Claude (or sent it a reply) from a chat's session: follow it,
    unless another chat that can still be told already does (a job reports to one chat)."""
    cid = from_env(None, opt_out, True)
    if not cid or cid == tid:
        return
    tasks = store.read()
    owner = ((tasks.get(tid) or {}).get(FIELD) or {}).get("chat")
    if owner and owner != cid and live(tasks.get(owner)):
        return
    from . import actions
    actions.edit(store, source, tid, {"notify_chat": cid})


def live(c: dict | None) -> bool:
    """A chat that can still be woken."""
    from . import chat
    return bool(c and chat.is_chat(c) and not chat.is_incognito(c) and not c["archived"]
                and c["status"] == "open" and c["assignee"] == "claude")


def env(task: dict | None, rep: dict | None = None) -> dict:
    """Extra environment for a turn of `task` (rep: the reply being answered; unused)."""
    from . import chat
    if not chat.is_chat(task) or chat.is_incognito(task):
        return {}
    return {ENV_CHAT: task["id"]}


# --- waking ----------------------------------------------------------------------

def stamp(r: dict) -> str:
    """Which settle of the run this is (a reply that finishes again is a new one)."""
    return f"{r['status']}|{r.get('finished') or ''}"


def outcome(t: dict, r: dict) -> str:
    if r["status"] == "done":
        return "done" if t["status"] != "open" or not t["assignee"] else "finished its turn"
    res = t.get("assignee_result") or r.get("result") or ""
    if res.startswith(("Claude failed", "Gave up after")):
        return "failed (handed back to Alex)"
    return "needs Alex (handed back with a question)"


def due(tasks: dict, runs: dict) -> dict[str, list[tuple[str, dict]]]:
    """Runs to tell, by chat: {chat id: [(run key, run)]}."""
    out: dict[str, list[tuple[str, dict]]] = {}
    for key, r in runs.items():
        if r.get("job") or r["status"] not in ("done", "handed_back"):
            continue
        t = tasks.get(r["task"])
        sub = (t or {}).get(FIELD)
        if not isinstance(sub, dict) or r.get("told") == stamp(r):
            continue
        if (sub.get("seen") or {}).get(key) == stamp(r):
            continue   # settled before it was subscribed (an old run of a task given to Claude again)
        out.setdefault(sub["chat"], []).append((key, r))
    return out


def message(tasks: dict, items: list[tuple[str, dict]], todo: str) -> str:
    n = len(items)
    parts = [WAKE_HEAD.format(n="a job" if n == 1 else f"{n} jobs")]
    for _, r in items:
        t = tasks[r["task"]]
        res = (t.get("assignee_result") or r.get("result") or "(no result text)").strip()
        if len(res) > RESULT_MAX:
            res = res[:RESULT_MAX].rstrip() + " [...]"
        parts.append(WAKE_JOB.format(id=t["id"], title=t["title"], outcome=outcome(t, r),
                                     result=res.replace("\n", "\n  ")))
    return "".join(parts) + WAKE_TAIL.format(todo=todo)


def wake(store, runs: dict, tasks: dict, todo: str) -> list[str]:
    """Queue a wake-up on each chat with jobs to tell (inside the dispatch state transaction, before
    the poller starts queued replies). Returns the chats woken."""
    woken = []
    for cid, items in due(tasks, runs).items():
        ok = live(tasks.get(cid))
        found = latest_run(runs, cid) if ok else None
        if ok and not found:
            continue   # its first turn hasn't saved a session yet: next poll
        with store.transaction("claude") as txn:
            for key, r in items:
                r["told"] = stamp(r)
                t = txn.tasks[r["task"]]
                if not ok or (r["status"] == "done" and (t["status"] != "open" or not t["assignee"])):
                    txn.set(t["id"], **{FIELD: None})   # finished for good (or nobody to tell): no more
                    txn.emit("edit", t["id"])
        if not ok:
            log(f"chat {cid} is gone, archived or not Claude's: not told about "
                + ", ".join(r["task"] for _, r in items))
            continue
        key, cr = found
        reps = cr.setdefault("replies", [])
        q = next((x for x in reps if x["status"] == "queued" and x.get("wake")), None)
        if q:   # one not started yet takes these too: one turn for all of them
            q["wake_runs"] = [*q["wake_runs"], *(k for k, _ in items if k not in q["wake_runs"])]
        else:
            q = {"id": secrets.token_hex(4), "time": now(), "status": "queued", "wake_runs": [k for k, _ in items]}
            reps.append(q)
        told = [(k, runs[k]) for k in q["wake_runs"] if k in runs]
        q["wake"] = list(dict.fromkeys(r["task"] for _, r in told))
        q["text"] = message(tasks, told, todo)
        data = {"from": "dispatcher", "text": q["text"], "reply": q["id"], "wake": q["wake"]}
        if q.get("step"):
            store.update_step(q["step"], data, summary=summary(tasks, q["wake"]))
        else:
            q["step"] = store.add_step(cid, key, "message", summary(tasks, q["wake"]), data, turn=len(reps))["id"]
        woken.append(cid)
        log(f"chat {cid}: told about {', '.join(q['wake'])}")
    return woken


def summary(tasks: dict, jobs: list[str]) -> str:
    """The message step's one line, shown in the chat as a note."""
    names = ", ".join(f"{j} ({first_line(tasks[j]['title'])[:40]})" if j in tasks else j for j in jobs)
    return f"{'Job' if len(jobs) == 1 else 'Jobs'} finished: {names}"
