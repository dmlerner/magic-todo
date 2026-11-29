"""The coordinator: cheap structured judgments about Claude runs (MTD-vxqobm; docs/orchestrator.md
"Build plan"). This part is the review of a run that ends `STATUS: done`.

A coordinator call is one `claude -p` with no tools, one turn, in an empty folder (route.ask), that
answers one JSON object which Python validates and applies. It cannot open files: the review checks
what the worker claimed against the task and the steps recorded during the run, it does not verify.

Review: runner.review_done calls Owner.review (dispatch's Tasks.review) after a run or reply ends
`done` and before it settles, outside the state lock. The answer is one of
  accept     settle as today (the task is completed),
  send_back  the same session is resumed at once with the reviewer's message,
  follow_up  (once the send-backs are used up) accept, with the caveat written into the result and
             what is still missing filed as a subtask for Claude (todo f4nq),
  alex      handed back to Alex with "Review: <reason>" on top, only for what only Alex can do
             (runner.DECIDE: his hands, money, irreversible steps...), never a preference.
Any failure (timeout, non-zero exit, the usage limit, nonsense) is an accept with the error kept:
the reviewer can delay a task by at most `coord_timeout`, never lose or complete one on its own.

Replay (MTD-5b74n7): `python -m magictodo.coordinator replay review` runs the review on past done runs
from a copy of the store, read-only (README "Coordinator: review"; result in docs/orchestrator.md
"Replay result").
"""

from __future__ import annotations

import collections
import datetime as dt
import json
from pathlib import Path

from . import route, runner
from .model import descendants, path_title

DIGEST_MAX = 12_000     # characters of a review digest (about 3k tokens)
NOTES_MAX = 2000
SUBTASKS_MAX = 30       # subtask lines
FINAL_MAX = 4000        # the worker's final message
FINAL_KEEP = 1500       # never clipped below this
FILES_MAX = 20
BASH_MAX = 15
FAILED_MAX = 10
REASON_MAX = 200
MESSAGE_MAX = 600
VERDICTS = ("accept", "send_back", "follow_up", "alex")
TITLE_MAX = 120         # a follow_up's subtask title

REVIEW_SYSTEM = """\
You review the work of an AI agent (Claude Code) that has just finished a task from Alex's to-do
list and said it is done. You see the task, facts recorded while the agent worked, and its final
message. You have no tools and cannot see any files. Answer with one JSON object and nothing else."""

REVIEW_PROMPT = """\
{digest}

## Your answer

One JSON object, one of:
{{"verdict": "accept", "reason": "<under 25 words>"}}
{choice}
{{"verdict": "alex", "reason": "<under 25 words: what Alex must do>"}}

- accept is the default. You cannot see files, so missing proof is never a reason to reject: if the
  final message says the work is done and nothing above contradicts it, accept.
- {verb} only when the final message or the recorded facts themselves show the task is not done
  and the agent can finish it alone: it says part was skipped or could not be done yet claims done;
  it answers something other than what the title asks; a deliverable the task asks for is named
  nowhere; subtasks are left open with no explanation; refused tool calls that mattered to the result;
  it offers a check or follow-up it could have done alone instead of doing it ("I didn't check X,
  want me to?", "should I also look at Y?"; todo h2da).{last}
- alex only when part of what the task asks is not done and only Alex himself can unblock it: his
  hands or his phone, a login only he has, spending money, something binding or irreversible, a
  message to another person, making something reachable from the public internet. Never for a
  design, product or wording choice or a preference: Alex's standing rule is that the agent makes
  those calls itself with the recommended default and he iterates later.
- Not alex when the task is done and what follows is Alex's own use of the result: reading it,
  editing or sending a draft he asked for, choosing whether to act on advice or findings. Caveats,
  open questions and "check before sending" notes are not unfinished work.
- Not alex when the agent has already set the remaining step to happen without Alex (a scheduled
  job or watcher that does it by itself) and he has nothing to decide: accept, even if the job waits
  for something he does anyway, like charging his watch.
- A refused tool call the agent then did another way is not a problem and not a reason for alex:
  Claude Code's own shell check refuses commands it cannot parse safely ("can't be sure it read this
  command the way the shell will") and rewriting the command (a script, plainer shell) is the right
  response, not a workaround of a rule. Only a refusal that left part of the task undone matters.
- Never judge code quality, style or taste.
"""


# What REVIEW_PROMPT offers besides accept and alex: a send-back while rounds are left, and on the last
# round (the send-backs used up) a follow-up instead, so the reviewer decides rather than hand Alex
# a task with no question in it (todo f4nq).
CHOICE = {False: dict(
    choice='{"verdict": "send_back", "reason": "<under 25 words>", "message": "<to the agent: what is missing, under 80 words>"}',
    verb="send_back", last=""), True: dict(
    choice='{"verdict": "follow_up", "reason": "<under 25 words: the caveat>", "title": "<under 12 words: the follow-up task>", '
           '"message": "<to the next agent: what is still missing, under 80 words>"}',
    verb="follow_up",
    last="""
- No send-backs are left for this run (any earlier one is under "Your earlier review"). Accept it
  with its caveats, or answer follow_up: the task is accepted, your reason is written into its result as
  a caveat, and what is still missing becomes a new task for another agent. Prefer accept when what
  is missing is small or optional.""")}
FOLLOW_UP_ONCE = """
- This task is itself a follow-up the reviewer filed: no follow_up of a follow-up. Accept it, with
  your caveat as the reason."""


# The review of a hand-back (MTD-eoblin): the run ended STATUS: needs-alex, or with no status line even
# when asked for one. Handing a task to Alex is right only when it asks him something DECIDE allows
# (runner.DECIDE); otherwise it is sent back once to decide and finish, and then settled done.
HANDBACK_SYSTEM = """\
You review how an AI agent (Claude Code) ended a task from Alex's to-do list. It did not say the task
is done: it {ended}, which hands the task back to Alex. You see the task, facts recorded while the
agent worked, and its final message. You have no tools and cannot see any files. Answer with one JSON
object and nothing else."""

HANDBACK_ENDED = {"needs-alex": "ended with STATUS: needs-alex",
                  None: "ended without a STATUS line, even when asked for one"}

HANDBACK_PROMPT = """\
{digest}

## Your answer

Alex's standing rule: the agent makes design, product and wording calls itself with its recommended
default, writes them down and finishes; he iterates later. A task goes back to him only for what
needs him. One JSON object, one of:
{{"verdict": "alex", "reason": "<under 25 words: what Alex must give or do>"}}
{choice}
{{"verdict": "accept", "reason": "<under 25 words>"}}

- alex when the final message asks Alex for something only he can give or do: his hands or his
  phone, a login, code or password only he has, spending money, something binding or irreversible
  (signing, paying, cancelling, deleting his data), a message to a person the agent may not contact,
  making something reachable from the public internet, changing his Google account or Assistant
  settings, or anything else the agent says its project's rules reserve for Alex. Also alex when
  the agent is stuck on a breakage it cannot fix alone (a tool or service down, access it lacks)
  and says so. When in doubt whether the ask is real, alex.
- {verb} when the message asks Alex nothing, or only a design, product or wording choice, a
  preference, "which option", "should I go ahead", or a confirmation of what the agent plans to do.{handback_last}
- accept when what the task asks for is done and the hand-back leaves Alex nothing to give: what
  follows is his own use of the result (reading it, sending a draft he asked for, acting on advice),
  or the ask is already with him elsewhere (the agent filed an "Ask Alex:" ticket for it, or set a
  check that runs by itself). The task is then settled done.
- Never judge code quality, style or taste.
"""

# What HANDBACK_PROMPT offers besides alex and accept, like CHOICE.
HANDBACK_CHOICE = {False: dict(
    choice='{"verdict": "send_back", "reason": "<under 25 words>", "message": "<to the agent: the decision to make '
           'with its recommended default, and what to finish, under 80 words>"}',
    verb="send_back", handback_last=" The agent is sent back once to decide and finish."), True: dict(
    choice='{"verdict": "follow_up", "reason": "<under 25 words: the caveat>", "title": "<under 12 words: the follow-up task>", '
           '"message": "<to the next agent: what is still missing, under 80 words>"}',
    verb="follow_up", handback_last="""
  It was already sent back once (under "Your earlier review") and still did not finish: the task is
  settled done with your reason as a caveat, and what is still missing becomes a new task for another
  agent. Prefer accept when what is missing is small or optional.""")}


def ask(prompt: str, *, kind: str, model: str, effort: str | None, system: str, timeout: float,
        task: str | None = None, key: str | None = None, cwd: str | Path | None = None) -> dict:
    """One coordinator call: route.ask (no tools, one turn, empty folder) with --effort. Returns
    {"text", "cost"}; raises RuntimeError on failure. Tests replace this."""
    return route.ask(prompt, model, kind, system=system, effort=effort, timeout=timeout,
                     task=task, key=key, cwd=cwd)


# --- the digest ----------------------------------------------------------------------

def clip_middle(text: str, n: int) -> str:
    if len(text) <= n:
        return text
    mark = f"\n[... {len(text) - n} characters cut ...]\n"
    keep = max(0, n - len(mark))
    return text[:keep - keep // 2] + mark + text[len(text) - keep // 2:]


def clip_end(text: str, n: int) -> str:
    return text if len(text) <= n else text[:max(0, n - 6)].rstrip() + " [...]"


def task_section(task: dict, tasks: dict) -> tuple[str, str]:
    """(title line, the rest) of the task part."""
    tid = task["id"]
    path = " > ".join(x for x in (path_title(tasks, tid) if tid in tasks else "", task["title"]) if x)
    rest = []
    if task.get("tags"):
        rest.append(f"Tags: {', '.join(task['tags'])}")
    if task.get("due"):
        rest.append(f"Due: {task['due']}")
    if task.get("repeat"):
        rest.append(f"Repeats: every {task['repeat'].get('every')}")
    if (task.get("notes") or "").strip():
        rest.append("Notes:\n" + clip_end(task["notes"].strip(), NOTES_MAX))
    subs = []

    def walk(pid, depth):
        for c in sorted((c for c in tasks.values() if c["parent"] == pid and not c["archived"]),
                        key=lambda c: c["created"] or ""):
            subs.append(f"{'  ' * depth}- [{'x' if c['status'] == 'done' else ' '}] {clip_end(c['title'], 150)}")
            walk(c["id"], depth + 1)
    walk(tid, 0)
    if subs:
        more = len(subs) - SUBTASKS_MAX
        rest.append("Subtasks:\n" + "\n".join(subs[:SUBTASKS_MAX]) + (f"\n(+{more} more)" if more > 0 else ""))
    return f"## The task\n\nTitle: {path}", "\n".join(rest)


def minutes(steps: list[dict]) -> float | None:
    try:
        a, b = dt.datetime.fromisoformat(steps[0]["time"]), dt.datetime.fromisoformat(steps[-1]["time"])
        return round((b - a).total_seconds() / 60, 1)
    except (IndexError, KeyError, TypeError, ValueError):
        return None


def evidence(task: dict, tasks: dict, run: dict, steps: list[dict], artifacts: list[dict]) -> str:
    """Facts collected in Python from the run record and the steps of this turn."""
    out = []
    start = next((s for s in steps if s["kind"] == "start"), None)
    model = (start or {}).get("data", {}).get("model") or run.get("model") or "default"
    turn = run.get("turn") or 0
    what = f"reply {turn} to Alex" if turn else f"attempt {run.get('attempts', 1)}"
    mins = minutes(steps)
    out.append(f"Run: {what}, model {model}" + (f", {mins} minutes" if mins is not None else ""))
    tools = [s for s in steps if s["kind"] == "tool"]
    counts = collections.Counter(s["data"].get("tool", "?") for s in tools)
    out.append("Tool calls: " + (", ".join(f"{k} {v}" for k, v in counts.most_common()) or "none"))
    files = list(dict.fromkeys(runner.short_path(s["data"]["file"]) for s in tools
                               if s["data"].get("tool") in runner.WRITE_TOOLS and s["data"].get("file")))
    if files:
        out.append("Files written:\n" + "\n".join(f"- {f}" for f in files[:FILES_MAX])
                   + (f"\n(+{len(files) - FILES_MAX} more)" if len(files) > FILES_MAX else ""))
    bash = [s["summary"] for s in tools if s["data"].get("tool") == "Bash"]
    if bash:
        out.append(f"Last {min(len(bash), BASH_MAX)} of {len(bash)} shell commands:\n"
                   + "\n".join(f"- {b}" for b in bash[-BASH_MAX:]))
    failed = [s for s in tools if s["data"].get("ok") is False]
    if failed:
        out.append(f"Failed tool calls ({len(failed)}):\n" + "\n".join(
            f"- {s['summary']}: {clip_end(runner.first_line(str(s['data'].get('output') or '')), 150)}"
            for s in failed[-FAILED_MAX:]))
    refusals = run.get("refusals") or []
    if run.get("refusal_count") or refusals:
        out.append(f"Refused tool calls: {run.get('refusal_count') or len(refusals)}\n"
                   + "\n".join(f"- {x.get('summary', '?')}: {clip_end(str(x.get('detail', '')), 150)}" for x in refusals[:3]))
    if artifacts:
        out.append("Deliverables it filed: " + ", ".join(f"{a['kind']} {a['target']}" for a in artifacts))
    left = [d for d in descendants(tasks, task["id"]) if d["status"] == "open" and not d["archived"]] \
        if task["id"] in tasks else []
    if left:
        out.append("Subtasks left open: " + "; ".join(clip_end(d["title"], 100) for d in left[:SUBTASKS_MAX]))
    return "## What was recorded while it worked\n\n" + "\n\n".join(out)


def review_digest(task: dict, tasks: dict, run: dict, steps: list[dict], body: str,
                  earlier: str | None = None, artifacts: list[dict] | None = None) -> str:
    """What the reviewer sees, at most DIGEST_MAX characters: the task, the facts, the worker's final
    message, and on a second round the reviewer's earlier message. Over the cap the middle of the
    facts goes first, then the end of the notes and subtasks, then the final message down to its first
    FINAL_KEEP characters; the title is never cut."""
    title, rest = task_section(task, tasks)
    ev = evidence(task, tasks, run, steps, artifacts or [])
    final = clip_end(body.strip() or "(empty)", FINAL_MAX)
    tail = ""
    if earlier:
        tail = ("\n\n## Your earlier review\n\nYou sent the work back with: " + clip_end(earlier, MESSAGE_MAX)
                + "\nThe agent's final message above is its answer to that.")

    def build():
        return (f"{title}\n{rest}\n\n{ev}\n\n## The agent's final message\n\n{final}{tail}").strip()
    over = len(build()) - DIGEST_MAX
    if over > 0:
        ev = clip_middle(ev, max(200, len(ev) - over))
        over = len(build()) - DIGEST_MAX
    if over > 0:
        rest = clip_middle(rest, max(0, len(rest) - over)) if len(rest) - over > 100 else ""
        over = len(build()) - DIGEST_MAX
    if over > 0:
        final = clip_end(final, max(FINAL_KEEP, len(final) - over))
    return build()


# --- the answer ----------------------------------------------------------------------

def parse_review(text: str) -> dict:
    """The reviewer's answer as {"verdict", "reason", "message"}: the first JSON object in it.
    Raises ValueError on no JSON, an unknown verdict, or send_back / follow_up without a message.
    A follow_up also has a "title" (its message's start when it gave none)."""
    i = text.find("{")
    if i < 0:
        raise ValueError(f"no JSON in the answer: {text[:200]!r}")
    a, _ = json.JSONDecoder().raw_decode(text[i:])
    if not isinstance(a, dict):
        raise ValueError("the answer is not a JSON object")
    verdict = str(a.get("verdict") or "").strip().lower().replace("-", "_").replace(" ", "_")
    if verdict not in VERDICTS:
        raise ValueError(f"unknown verdict {verdict!r}")
    message = str(a.get("message") or "").strip()
    if verdict in ("send_back", "follow_up") and not message:
        raise ValueError(f"{verdict} without a message")
    rec = {"verdict": verdict, "reason": clip_end(str(a.get("reason") or "").strip(), REASON_MAX),
           "message": clip_end(message, MESSAGE_MAX) if verdict in ("send_back", "follow_up") else ""}
    if verdict == "follow_up":
        rec["title"] = clip_end(" ".join(str(a.get("title") or message).split()), TITLE_MAX)
    return rec


def review(task: dict, tasks: dict, run: dict, steps: list[dict], body: str, *, model: str,
           effort: str | None, timeout: float, earlier: str | None = None, artifacts: list[dict] | None = None,
           key: str | None = None, cwd: str | None = None, runs: dict | None = None,
           kind: str = "coord-review", final: bool = False, follow_up_ok: bool = True,
           status: str | None = "done") -> dict:
    """Review a run that ended `status`: done (REVIEW_PROMPT), or needs-alex / None for no status
    line, a hand-back (HANDBACK_PROMPT, MTD-eoblin). Never raises: any failure keeps what the run
    said, {"verdict": "accept"} for done and {"verdict": "alex"} for a hand-back, with the "error".
    `final`: the send-backs are used up, so it offers follow_up instead of send_back (CHOICE);
    `follow_up_ok` False (the task is a follow-up already) says not to file another.
    Returns {at, model, verdict, reason, message, cost, error, handback}. `kind` is the metrics kind
    (coord-replay for the replay below)."""
    handback = status != "done"
    keep = "alex" if handback else "accept"
    rec = {"at": dt.datetime.now().astimezone().isoformat(timespec="seconds"), "model": model,
           "verdict": keep, "reason": "", "message": "", "cost": None, "error": None, "handback": handback}
    try:
        blocked = runner.quota_block(runs or {})
        if blocked:
            raise RuntimeError(f"Claude's usage limit is reached until {blocked}")
        digest = review_digest(task, tasks, run, steps, body, earlier, artifacts)
        once = FOLLOW_UP_ONCE if final and not follow_up_ok else ""
        if handback:
            c = HANDBACK_CHOICE[bool(final)]
            prompt = HANDBACK_PROMPT.format(digest=digest, choice=c["choice"], verb=c["verb"],
                                            handback_last=c["handback_last"] + once)
            system = HANDBACK_SYSTEM.format(ended=HANDBACK_ENDED.get(status, HANDBACK_ENDED["needs-alex"]))
        else:
            c = CHOICE[bool(final)]
            prompt = REVIEW_PROMPT.format(digest=digest, choice=c["choice"], verb=c["verb"], last=c["last"] + once)
            system = REVIEW_SYSTEM
        res = ask(prompt, kind=kind, model=model, effort=effort, system=system,
                  timeout=timeout, task=task.get("id"), key=key, cwd=cwd)
        rec["cost"] = res.get("cost")
        rec.update(parse_review(res["text"]))
    except Exception as e:   # noqa: BLE001  (a review must never stop or lose a result)
        rec.update(verdict=keep, reason="", message="", error=f"{type(e).__name__}: {e}"[:300])
    return rec


# --- intake: size a new Claude task before its first run (MTD-oex446) ----------------------------

INTAKE_ACTIONS = ("run", "split", "plan")
INTAKE_PEERS = 10       # other open Claude tasks in the folder
INTAKE_RUNS = 5         # finished runs in the folder, for calibration
INTAKE_ENABLED = ("run",)   # actions offered by default; dispatch.intake_actions adds split (MTD-jc4sr2) and plan (MTD-qlekld)
SPLIT_MIN, SPLIT_MAX = 2, 6     # parts of a split
PART_TITLE_MAX = 200
PART_NOTES_MAX = 2000
READY_MAX = 10          # the project's `pb ready` titles in a split digest
MEMORY_MAX = 1500       # characters of the folder's Claude auto-memory MEMORY.md in a split digest

INTAKE_SYSTEM = """\
You size new tasks on Alex's to-do list before an AI agent (Claude Code) starts them, so a small
task is not given the most expensive model. You see the task and some context. You have no tools
and cannot see any files. Answer with one JSON object and nothing else."""

INTAKE_PROMPT = """\
{digest}

## Your answer

One JSON object:
{{"action": "run", "size": "trivial" | "routine" | "hard", "reason": "<under 20 words>"}}
{split}{plan}
The size picks the agent's model: trivial and routine run on Sonnet (cheaper), hard on Opus (the strongest).
- trivial: a lookup, a quick question about something that exists (how it works, why it shows what it
  shows, what a setting is), one small mechanical edit (a rename, a one-line change or a typo whose
  place is already named), adding or changing a to-do, a status check. Nothing to design, nothing
  risky, no investigation across several files, likely under ten tool calls and a few minutes.
- routine: clear work with a known shape that needs no deep judgment: looking things up and summarising
  them, research summaries, a small edit or a mechanical change (even over a few files, when what to
  change is plain), ops (restart, check, clean up, move, re-run, install), a status report, a short
  draft, filling a form whose answers are known.
- hard: design or architecture, debugging a bug whose cause is not known, changes across many files,
  anything vague or ambiguous where the agent must work out what is wanted, anything with real stakes in
  money, legal matters, health or messages to other people, and anything you are unsure about. A wrong
  "routine" gives a weaker agent, a wrong "hard" only costs quota, so when in doubt it is hard.
- You cannot answer the task yourself. A question is still a (trivial) run: the agent can look things up.
- Use the past runs below only as a calibration of what work in this folder costs.
{split_rules}"""

INTAKE_SPLIT = """\
or, only when the task is clearly several separable pieces of work:
{"action": "split", "independent": true | false, "reason": "<under 20 words>",
 "subtasks": [{"title": "<under 200 characters>", "notes": "...", "size": "trivial" | "routine" | "hard"}, ...]}
"""

INTAKE_PLAN = """\
or, only when the task needs real design before anyone should start:
{"action": "plan", "reason": "<under 20 words>"}
"""

INTAKE_PLAN_RULES = """\
- plan: a Fable session (the most expensive model, a scarce quota) first writes a plan, and the task then
  runs on the plan. Only for work that needs real design before anyone should start: a new system or
  architecture, or a job that must first be broken into many tickets. Never for anything a worker can
  just begin, however large. When unsure, "run".
"""

INTAKE_SPLIT_RULES = """\
- split: 2 to 6 parts, in the order they must run. Each part runs as a fresh agent session that sees
  only this task, its own title and notes, and the earlier parts' results, so its title and notes must
  say everything it needs: what to make or find, where, and what done looks like. After the parts, one
  more session checks the whole. Split only when the task is clearly several separable pieces of work:
  different deliverables, or one long job where each piece is over about 30 minutes. A task one session
  covers with its own 2 to 7 progress steps is "run", and so is anything you are unsure about.
  independent: true only when no part needs another part's result. size: per part, as above.
"""


def minutes_between(a: str | None, b: str | None) -> float | None:
    try:
        return round((dt.datetime.fromisoformat(b) - dt.datetime.fromisoformat(a)).total_seconds() / 60, 1)
    except (TypeError, ValueError):
        return None


def run_minutes(run: dict) -> float | None:
    return minutes_between((run.get("starts") or [None])[0], run.get("finished"))


def folder_rel(cwd: str | None) -> str | None:
    """A folder relative to life/, or the path as given when it is elsewhere."""
    if not cwd:
        return None
    from .pebble import life_root
    p = Path(cwd).expanduser()
    try:
        return str(p.relative_to(life_root())) or "."
    except ValueError:
        return str(p)


def intake_digest(task: dict, ctx: dict) -> str:
    """What the intake call sees, at most DIGEST_MAX characters. ctx: tasks (all), runs (all run
    records), route (the routing record or None), attachments (file names), life (the life/ folder,
    default pebble.life_root())."""
    tasks, runs = ctx.get("tasks") or {}, ctx.get("runs") or {}
    out = [f"## The task\n\n{route.task_text(task)}"]
    if ctx.get("attachments"):
        out[0] += "\nAttachments: " + ", ".join(ctx["attachments"][:10])
    cwd = task.get("assignee_cwd")
    where = []
    rel = folder_rel(cwd)
    if rel:
        s = route.summary(Path(cwd).expanduser())
        where.append(f"Runs in life/{rel}" + (f": {s}" if s else ""))
    else:
        where.append("Runs in scratch: a one-off")
    rec = ctx.get("route") or {}
    if rec.get("reason"):
        where.append(f"Why there: {rec['reason']}")
    out.append("## Where it will run\n\n" + "\n".join(where))
    peers = claude_peers(tasks, runs, lambda x: bool(cwd) and x.get("assignee_cwd") == cwd, task["id"])
    if peers:
        out.append("## Other open Claude tasks in that folder\n\n" + "\n".join(peers[:INTAKE_PEERS]))
    past = [r for r in runs.values() if not r.get("job") and r.get("status") == "done" and cwd
            and r.get("cwd") == cwd and r.get("finished")]
    past.sort(key=lambda r: r["finished"])
    if past:
        lines = []
        for r in past[-INTAKE_RUNS:]:
            m, cost = run_minutes(r), r.get("api_equiv_usd")
            lines.append(f"- {clip_end(r.get('title') or '', 100)}: model {r.get('model') or 'default'}, "
                         + (f"{m} min, " if m is not None else "")
                         + (f"${cost:.2f}" if cost is not None else "cost unknown"))
        out.append("## The last finished runs in that folder\n\n" + "\n".join(lines))
    if ctx.get("split") and cwd:
        ready = ready_titles(cwd)
        if ready:
            out.append("## The project's open tickets (pb ready)\n\n" + "\n".join(f"- {clip_end(x, 120)}" for x in ready))
        mem = memory_head(cwd)
        if mem:
            out.append("## The project's memory (MEMORY.md, start)\n\n" + mem)
    text = "\n\n".join(out)
    return text if len(text) <= DIGEST_MAX else clip_middle(text, DIGEST_MAX)


NEEDS_ALEX = "needs-alex"


def claude_peers(tasks: dict, runs: dict, here, skip: str | None = None) -> list[str]:
    """"- <title> (<state>)" for each open, unarchived Claude task for which here(task) holds, but
    `skip`; state is needs Alex, running, queued (never run) or open."""
    ran = {r["task"] for r in runs.values() if not r.get("job")}
    run_state = {r["task"]: r for r in runs.values() if not r.get("job")}
    out = []
    for t in tasks.values():
        if t["id"] == skip or t["assignee"] != "claude" or t["status"] != "open" or t["archived"] or not here(t):
            continue
        if NEEDS_ALEX in t["tags"]:
            state = "needs Alex"
        elif run_state.get(t["id"], {}).get("status") == "running":
            state = "running"
        else:
            state = "queued" if t["id"] not in ran else "open"
        out.append(f"- {clip_end(t['title'], 120)} ({state})")
    return out


def ready_titles(cwd: str) -> list[str]:
    """Up to READY_MAX titles of the folder's Pebble project's `pb ready` tickets (open, no open
    blocker), from the app's ticket index (pebble.cached_tickets: no pb call); [] when the folder is
    not in a Pebble project or the index has not read it."""
    from . import pebble
    try:
        tickets = pebble.cached_tickets(Path(cwd).expanduser())
    except Exception:   # noqa: BLE001  (context only)
        return []
    return [t["title"] for t in tickets or [] if t.get("status") == "open" and not t.get("blocked_by")][:READY_MAX]


def memory_file(cwd: str) -> Path:
    """Claude Code's auto-memory index for sessions started in `cwd`."""
    import re
    return Path.home() / ".claude/projects" / re.sub(r"[^A-Za-z0-9]", "-", str(Path(cwd).expanduser())) / "memory/MEMORY.md"


def memory_head(cwd: str) -> str:
    try:
        text = memory_file(cwd).read_text(errors="replace").strip()
    except OSError:
        return ""
    return clip_end(text, MEMORY_MAX) if text else ""


INTAKE_SIZES = ("trivial", "routine", "hard")   # todo 6fn9: Sonnet + low effort, Sonnet, Opus (taskmodel.py)


def size_of(v) -> str:
    """An answer's size: trivial, routine or hard; anything else (an old "normal", junk) is hard."""
    v = str(v or "").strip().lower()
    return v if v in INTAKE_SIZES else "hard"


def parse_intake(text: str, allowed_actions=INTAKE_ENABLED) -> dict:
    """The answer as {"action", "size", "reason"} (plus "subtasks" and "independent" for a split).
    An action that is not in allowed_actions becomes run/normal. Raises ValueError on no JSON or an
    unknown action."""
    i = text.find("{")
    if i < 0:
        raise ValueError(f"no JSON in the answer: {text[:200]!r}")
    a, _ = json.JSONDecoder().raw_decode(text[i:])
    if not isinstance(a, dict):
        raise ValueError("the answer is not a JSON object")
    action = str(a.get("action") or "").strip().lower()
    if action not in INTAKE_ACTIONS:
        raise ValueError(f"unknown action {action!r}")
    reason = clip_end(str(a.get("reason") or "").strip().rstrip("."), REASON_MAX)
    if action not in allowed_actions:
        return {"action": "run", "size": "hard", "reason": reason}
    if action == "run":
        return {"action": "run", "size": size_of(a.get("size")), "reason": reason}
    if action == "plan":
        return {"action": "plan", "size": "hard", "reason": reason}
    # A split with a bad part list is refused whole (run/normal): 2 to 6 parts, every title non-empty
    # and under PART_TITLE_MAX characters.
    raw = a.get("subtasks")
    run = {"action": "run", "size": "hard", "reason": reason}
    if not isinstance(raw, list) or not SPLIT_MIN <= len(raw) <= SPLIT_MAX:
        return run
    subs = []
    for s in raw:
        title = str(s.get("title") or "").strip() if isinstance(s, dict) else ""
        if not title or len(title) > PART_TITLE_MAX:
            return run
        subs.append({"title": title, "notes": clip_end(str(s.get("notes") or "").strip(), PART_NOTES_MAX),
                     "size": size_of(s.get("size"))})
    return {"action": "split", "size": "hard", "reason": reason, "independent": a.get("independent") is True,
            "subtasks": subs}


def intake_prompt(task: dict, ctx: dict, actions=INTAKE_ENABLED) -> str:
    """The intake prompt, offering only `actions` (split adds the project's ready tickets and memory to
    the digest)."""
    split, plan = "split" in actions, "plan" in actions
    return INTAKE_PROMPT.format(digest=intake_digest(task, {**ctx, "split": split}),
                                split=INTAKE_SPLIT if split else "", plan=INTAKE_PLAN if plan else "",
                                split_rules=(INTAKE_SPLIT_RULES if split else "") + (INTAKE_PLAN_RULES if plan else ""))


def intake(task: dict, ctx: dict, cfg: dict, actions=INTAKE_ENABLED) -> dict:
    """Size a new task, offering `actions` (run; split when dispatch.intake_actions allows it). Never
    raises: any failure is {"action": "run", "size": "hard", "error": ...}. Returns {at, model,
    action, size, reason, cost, error}, plus subtasks and independent for a split."""
    rec = {"at": dt.datetime.now().astimezone().isoformat(timespec="seconds"), "model": cfg.get("coord_model"),
           "action": "run", "size": "hard", "reason": "", "cost": None, "error": None}
    try:
        blocked = runner.quota_block(ctx.get("runs") or {})
        if blocked:
            raise RuntimeError(f"Claude's usage limit is reached until {blocked}")
        prompt = intake_prompt(task, ctx, actions)
        res = ask(prompt, kind=ctx.get("kind", "coord-intake"), model=cfg["coord_model"],
                  effort=cfg.get("coord_effort"), system=INTAKE_SYSTEM, timeout=cfg.get("coord_timeout", 90),
                  task=task.get("id"), cwd=task.get("assignee_cwd") or None)
        rec["cost"] = res.get("cost")
        rec.update(parse_intake(res["text"], actions))
    except Exception as e:   # noqa: BLE001  (sizing must never hold or lose a task)
        rec.update(action="run", size="hard", reason="", error=f"{type(e).__name__}: {e}"[:300])
    return rec


# --- follow-through: Alex answered an Ask Alex ticket (MTD-zp8btv) -------------------------

FOLLOWUP_ACTIONS = ("task", "none")
FOLLOWUP_TITLE_MAX = 80
FOLLOWUP_NOTES_MAX = 1500
FOLLOWUP_BLOCKS_MAX = 10

FOLLOWUP_SYSTEM = """\
You are the coordinator of Alex's AI agents (Claude Code sessions). An agent asked Alex a question
in a ticket ("Ask Alex: ...") and stopped; Alex has just answered it in his to-do app. You decide
whether a new agent session should start now to carry on with the work. You have no tools and cannot
see any files. Answer with one JSON object and nothing else."""

FOLLOWUP_PROMPT = """\
{digest}

## Your answer

One JSON object, one of:
{{"action": "task", "title": "<imperative, under 80 characters>", "notes": "<to the agent: what to do now that Alex answered, naming the ticket ids, under 120 words>", "size": "trivial" or "normal", "reason": "<under 20 words>"}}
{{"action": "none", "reason": "<under 20 words>"}}

Rules:
- task: the answer lets blocked work go ahead (the ticket and the tickets it blocks). The agent will
  work in this project's folder, read the ticket with `pb show <id>`, act on Alex's answer, and close
  or update the tickets as the project says. Title it by the work, not by the question.
- none: an open Claude task listed above already covers this work (it is queued, running, or will be
  picked up), or the answer needs no work at all (Alex said drop it, or the decision is all there is
  and nothing waits on it).
- size trivial: the work left is a small mechanical step (record the decision, close the ticket, one
  small edit). Everything else, and anything unsure, is normal.
- Never ask Alex again; he answered.
"""


def project_peers(tasks: dict, runs: dict, project: str) -> list[str]:
    """Open Claude tasks whose folder is the project or inside it."""
    root = Path(project)

    def here(t):
        cwd = t.get("assignee_cwd")
        if not cwd:
            return False
        p = Path(cwd).expanduser()
        return p == root or root in p.parents
    return claude_peers(tasks, runs, here)


def followup_digest(a: dict, ctx: dict) -> str:
    """What the follow-up call sees, at most DIGEST_MAX characters. a: pebble.answered's record plus
    "project" (the folder). ctx: tasks, runs, blocks (titles of the tickets it blocks, "<id> <title>")."""
    rel = folder_rel(a["project"]) or a["project"]
    when = a["time"].isoformat(timespec="minutes") if hasattr(a["time"], "isoformat") else str(a["time"])
    out = [f"## The ticket\n\nProject: life/{rel}\nTicket {a['id']}: {a['title']}\n\n"
           f"{clip_end((a.get('description') or '').strip(), NOTES_MAX) or '(no description)'}",
           f"## Alex's answer ({when})\n\n{clip_end(a['answer'], NOTES_MAX)}"]
    blocks = ctx.get("blocks") or []
    if blocks:
        out.append("## Tickets waiting on it\n\n" + "\n".join(f"- {clip_end(b, 150)}" for b in blocks[:FOLLOWUP_BLOCKS_MAX]))
    if a.get("owner"):
        out.append(f"## Expected to be picked up\n\nBy rule, {a['owner']}, but it has not since Alex answered.")
    peers = project_peers(ctx.get("tasks") or {}, ctx.get("runs") or {}, a["project"])
    out.append("## Open Claude tasks in this project\n\n" + ("\n".join(peers[:INTAKE_PEERS]) if peers else "(none)"))
    text = "\n\n".join(out)
    return text if len(text) <= DIGEST_MAX else clip_middle(text, DIGEST_MAX)


def parse_followup(text: str) -> dict:
    """{"action": "task", "title", "notes", "size", "reason"} or {"action": "none", "reason"}.
    Raises ValueError on no JSON, an unknown action, or a task without a title."""
    i = text.find("{")
    if i < 0:
        raise ValueError(f"no JSON in the answer: {text[:200]!r}")
    a, _ = json.JSONDecoder().raw_decode(text[i:])
    if not isinstance(a, dict):
        raise ValueError("the answer is not a JSON object")
    action = str(a.get("action") or "").strip().lower()
    if action not in FOLLOWUP_ACTIONS:
        raise ValueError(f"unknown action {action!r}")
    reason = clip_end(str(a.get("reason") or "").strip().rstrip("."), REASON_MAX)
    if action == "none":
        return {"action": "none", "reason": reason}
    title = " ".join(str(a.get("title") or "").split())
    if not title:
        raise ValueError("a task with no title")
    return {"action": "task", "title": clip_end(title, FOLLOWUP_TITLE_MAX), "reason": reason,
            "notes": clip_end(str(a.get("notes") or "").strip(), FOLLOWUP_NOTES_MAX),
            "size": "trivial" if str(a.get("size") or "").strip().lower() == "trivial" else "normal"}


def followup(a: dict, ctx: dict, cfg: dict) -> dict:
    """Decide what an answered Ask Alex ticket starts. Never raises: a failure is {"action":
    "error", "error": ...}. Returns {at, model, action, reason, cost, error} plus title, notes, size."""
    rec = {"at": dt.datetime.now().astimezone().isoformat(timespec="seconds"), "model": cfg.get("coord_model"),
           "action": "error", "reason": "", "cost": None, "error": None}
    try:
        blocked = runner.quota_block(ctx.get("runs") or {})
        if blocked:
            raise RuntimeError(f"Claude's usage limit is reached until {blocked}")
        prompt = FOLLOWUP_PROMPT.format(digest=followup_digest(a, ctx))
        res = ask(prompt, kind="coord-followup", model=cfg["coord_model"], effort=cfg.get("coord_effort"),
                  system=FOLLOWUP_SYSTEM, timeout=cfg.get("coord_timeout", 90), cwd=a["project"])
        rec["cost"] = res.get("cost")
        rec.update(parse_followup(res["text"]))
    except Exception as e:   # noqa: BLE001  (a failure adds nothing; the ticket stays in the app's list)
        rec.update(action="error", error=f"{type(e).__name__}: {e}"[:300])
    return rec


# --- replay: the review on past runs (MTD-5b74n7) -------------------------------------------

def copy_store(dest_dir: Path, src: Path | None = None):
    """A Store on a copy of the database (the live one by default), made with the SQLite backup API
    from a read-only connection: the replay never opens the source for writing."""
    import sqlite3
    from .store import Store
    src = Path(src) if src else Store().db_path
    dest = Path(dest_dir) / "todo.db"
    a = sqlite3.connect(f"file:{src}?mode=ro", uri=True)
    b = sqlite3.connect(dest)
    try:
        a.backup(b)
    finally:
        a.close()
        b.close()
    return Store(data_dir=dest_dir, db=dest)


def _when(stamp: str) -> dt.datetime:
    return dt.datetime.fromisoformat(stamp).astimezone()


def rewind(tasks: dict, events: list[dict], since: str) -> dict:
    """The tasks as they were just before `since`: every event at or after it undone, newest first
    (each event's changes hold [old, new] per field; an add's task is dropped)."""
    out = json.loads(json.dumps(tasks))
    cut = _when(since)
    for ev in reversed(events):
        try:
            if _when(ev["time"]) < cut:
                break
        except (KeyError, TypeError, ValueError):
            continue
        for tid, fields in (ev.get("changes") or {}).items():
            if tid in out and isinstance(fields, dict):
                for f, v in fields.items():
                    if isinstance(v, list) and len(v) == 2:
                        out[tid][f] = v[0]
        if ev.get("op") == "add":
            out.pop((ev.get("snapshot") or {}).get("id") or ev.get("task"), None)
    return out


def replay_case(store, key: str, run: dict, tasks: dict, events: list[dict] | None = None,
                ended: str = "done") -> dict | None:
    """What the review saw (or would have seen) when run `key` first ended `ended` (done, or
    needs-alex for a hand-back: then "status" is None when that turn had no status line, else
    needs-alex): the task and its
    subtasks as they were then (tasks rewound through `events`; as they are now without them), the
    run record at that turn, that attempt's steps, the final message and its artifacts; and whether
    Alex followed up afterwards (a reply, another cycle, or the task reopened, judged on the task
    as it is now). None when no turn of the run ended so or the task is gone."""
    now = tasks.get(run.get("task"))
    if not now:
        return None
    steps = store.steps(run=key)
    done = next((i for i, s in enumerate(steps) if s["kind"] == "result" and s["data"].get("status") == ended), None)
    if done is None:
        return None
    res = steps[done]
    turn = res["turn"]
    then = rewind(tasks, events, res["time"]) if events else tasks
    t = then.get(now["id"], now)
    mine = [s for s in steps[:done] if s["turn"] == turn and not (s["kind"] == "text" and "review" in s["data"])]
    starts = [i for i, s in enumerate(mine) if s["kind"] == "start" and not s["data"].get("after_review")]
    mine = mine[starts[-1]:] if starts else mine
    later = steps[done + 1:]
    why = []
    if any(s["kind"] == "message" for s in later):
        why.append("replied")
    if any(s["kind"] == "start" and s["turn"] == 0 for s in later):
        why.append("ran again")
    if now["status"] == "open" and not now["archived"] and not now.get("repeat"):
        why.append("reopened")
    artifacts = [a for a in store.artifacts(task=t["id"]) if a["run"] == key and a["time"] <= res["time"][:19]]
    status = None if ended != "done" and any(s["data"].get("status_resume") for s in mine) else ended
    return {"key": key, "task": t, "tasks": then, "run": {**run, "turn": turn}, "steps": mine, "status": status,
            "body": str(res["data"].get("text") or ""), "artifacts": artifacts, "followed_up": ", ".join(why)}


def replay_runs(store, last: int, keys: list[str] | None = None, status: str = "done") -> list[tuple[str, dict]]:
    """The last `last` dispatched runs (not jobs) whose record says `status` (done, or handed_back),
    newest first, or the named ones."""
    runs = store.runs()
    if keys:
        return [(k, runs[k]) for k in keys if k in runs]
    done = [(k, r) for k, r in runs.items() if not r.get("job") and not str(r.get("task", "")).startswith("job:")
            and r.get("status") == status]
    return list(reversed(done))[:last]


def replay(last: int = 20, *, model: str = "sonnet", effort: str | None = "low", timeout: float = 90,
           keys: list[str] | None = None, src: Path | None = None, out=print, handback: bool = False) -> list[dict]:
    """Run the review on past done runs, read-only (a copy of the store), and print one row per run
    and the totals. `handback`: on past hand-backs instead (runs handed_back whose turn ended
    needs-alex or with no status line; MTD-eoblin), the hand-back review. Metrics kind
    coord-replay. Returns the rows."""
    import tempfile
    import time
    rows = []
    with tempfile.TemporaryDirectory(prefix="todo-replay-") as tmp:
        store = copy_store(Path(tmp), src)
        tasks, runs, events = store.read(), store.runs(), store.events()
        for key, run in replay_runs(store, last, keys, "handed_back" if handback else "done"):
            case = replay_case(store, key, run, tasks, events, "needs-alex" if handback else "done")
            if not case:
                continue
            t0 = time.monotonic()
            rec = review(case["task"], case["tasks"], case["run"], case["steps"], case["body"], model=model, effort=effort,
                         timeout=timeout, artifacts=case["artifacts"], key=key, cwd=run.get("cwd"), runs=runs,
                         kind="coord-replay", status=case["status"])
            rows.append({"key": key, "task": case["task"]["id"], "title": case["task"]["title"],
                         "ended": case["status"] or "no STATUS", "body": clip_end(case["body"], 600),
                         "verdict": rec["verdict"], "reason": rec["error"] and f"(error: {rec['error']})" or rec["reason"],
                         "message": rec["message"], "cost": rec["cost"], "seconds": round(time.monotonic() - t0, 1),
                         "followed_up": case["followed_up"]})
    out(f"{'task':<5} {'verdict':<9} {'cost':>7} {'secs':>5}  {'followed up':<20} title / reason")
    for r in rows:
        cost = f"{r['cost']:.4f}" if r["cost"] is not None else "-"
        out(f"{r['task']:<5} {r['verdict']:<9} {cost:>7} {r['seconds']:>5}  {r['followed_up'] or '-':<20} "
            f"{clip_end(r['title'], 60)}\n{'':<50}{r['reason']}" + (f"\n{'':<50}> {r['message']}" if r["message"] else ""))
    if rows:
        counts = collections.Counter(r["verdict"] for r in rows)
        costs = [r["cost"] for r in rows if r["cost"] is not None]
        out(f"\n{len(rows)} runs ({model}, effort {effort}): "
            + ", ".join(f"{v} {counts[v]}" for v in VERDICTS)
            + f"; followed up {sum(1 for r in rows if r['followed_up'])}"
            + (f"; mean cost ${sum(costs) / len(costs):.4f}" if costs else "")
            + f"; mean {sum(r['seconds'] for r in rows) / len(rows):.1f} s")
    return rows


def replay_intake(last: int = 30, *, model: str = "haiku", effort: str | None = "low", timeout: float = 90,
                  src: Path | None = None, out=print) -> list[dict]:
    """Size the last `last` top-level Claude tasks that ran, read-only (a copy of the store), as intake
    would have at their first run, and print the verdict next to what the runs really were (model,
    minutes, tool calls, subagents, cost). Metrics kind coord-replay. Returns the rows."""
    import tempfile
    rows = []
    with tempfile.TemporaryDirectory(prefix="todo-replay-") as tmp:
        store = copy_store(Path(tmp), src)
        tasks, runs, events = store.read(), store.runs(), store.events()
        by_task: dict[str, list[tuple[str, dict]]] = {}
        for k, r in runs.items():
            if not r.get("job") and r.get("task") and r.get("starts") and not str(r["task"]).startswith("job:"):
                by_task.setdefault(r["task"], []).append((k, r))
        firsts = []
        for tid, rs in by_task.items():
            t = tasks.get(tid)
            if t and t["parent"] is None and t["assignee"] == "claude" and not any(
                    x.startswith(("model:", "effort:")) for x in t["tags"]):
                rs.sort(key=lambda kr: kr[1]["starts"][0])
                firsts.append((rs[0][1]["starts"][0], tid, rs))
        firsts.sort(reverse=True)
        for start, tid, rs in firsts[:last]:
            then = rewind(tasks, events, start) if events else tasks
            t = then.get(tid, tasks[tid])
            before = {k: r for k, r in runs.items() if r.get("finished") and r["finished"] < start}
            rec = intake(t, {"tasks": then, "runs": before, "kind": "coord-replay"},
                         {"coord_model": model, "coord_effort": effort, "coord_timeout": timeout})
            steps = [s for k, _ in rs for s in store.steps(run=k) if s["kind"] == "tool"]
            real = rs[0][1]
            rows.append({"task": tid, "title": t["title"], "action": rec["action"], "size": rec["size"],
                         "reason": rec["error"] and f"(error: {rec['error']})" or rec["reason"],
                         "cost": rec["cost"], "model": real.get("model") or "default",
                         "minutes": sum(m for _, r in rs if (m := run_minutes(r)) is not None),
                         "tools": len(steps), "subagents": sum(1 for s in steps if s["data"].get("tool") == "Agent"),
                         "real_cost": sum(r.get("api_equiv_usd") or 0 for _, r in rs)})
    out(f"{'task':<5} {'size':<8} {'real model':<10} {'min':>5} {'tools':>5} {'subag':>5} {'cost':>6}  title / reason")
    for r in rows:
        out(f"{r['task']:<5} {r['size']:<8} {r['model']:<10} {r['minutes']:>5.1f} {r['tools']:>5} {r['subagents']:>5} "
            f"{r['real_cost']:>6.2f}  {clip_end(r['title'], 60)}\n{'':<48}{r['reason']}")
    if rows:
        tri = [r for r in rows if r["size"] == "trivial"]
        bad = [r for r in tri if r["minutes"] > 20 or r["subagents"]]
        calls = [r["cost"] for r in rows if r["cost"] is not None]
        out(f"\n{len(rows)} tasks ({model}, effort {effort}): trivial {len(tri)}, normal {len(rows) - len(tri)}; "
            f"trivial with a run over 20 min or subagents: {len(bad)}; real cost of the trivial ones "
            f"${sum(r['real_cost'] for r in tri):.2f}, of all ${sum(r['real_cost'] for r in rows):.2f}"
            + (f"; mean call ${sum(calls) / len(calls):.4f}" if calls else ""))
    return rows


def main(argv: list[str] | None = None) -> int:
    import argparse
    p = argparse.ArgumentParser(prog="python -m magictodo.coordinator")
    sub = p.add_subparsers(dest="cmd", required=True)
    rp = sub.add_parser("replay", help="run a coordinator call on past runs, read-only")
    rp.add_argument("what", choices=["review", "handback", "intake"])
    rp.add_argument("--last", type=int)
    rp.add_argument("--model", default=None)
    rp.add_argument("--effort", default="low")
    rp.add_argument("--timeout", type=float, default=90)
    rp.add_argument("--keys", help="comma-separated run keys instead of the last N")
    rp.add_argument("--json", help="also write the rows to this file")
    a = p.parse_args(argv)
    if a.what == "intake":
        rows = replay_intake(a.last or 30, model=a.model or "haiku", effort=a.effort or None, timeout=a.timeout)
    else:
        rows = replay(a.last or 20, model=a.model or "sonnet", effort=a.effort or None, timeout=a.timeout,
                      keys=a.keys.split(",") if a.keys else None, handback=a.what == "handback")
    if a.json:
        Path(a.json).write_text(json.dumps(rows, indent=1, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
