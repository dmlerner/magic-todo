"""todo-dispatch: run tasks assigned to Claude as `claude -p` sessions.

    todo-dispatch poll [--dry-run]   # what the systemd timer runs every 2 minutes
    todo-dispatch status             # recent runs, today's count, whether a run is going
    todo-dispatch _run KEY           # internal: runs claude inside the transient unit
    todo-dispatch _reply KEY         # internal: runs Alex's queued reply to that run

When a task is
assigned to claude, open, not hidden (nor under a hidden or archived parent; a done parent
is fine: a subtask under a finished task is a follow-up) and not yet
dispatched in its current cycle, the poller records the dispatch and starts a transient unit
`todo-dispatch-run-<task id>`, which runs `claude -p` in the task's working directory.
Up to max_parallel at once; the rest wait. The poller's only AI call is routing (route.py): a
new top-level task with no folder is first given one (a project, a new project, or scratch). There is no daily cap: quota.py decides what may
start (out of usage, the 90% weekly reserve, runaway pauses; tag `now`, replies and chats are exempt
from the last two). docs/quota.md.

A *cycle* is one round of a task: its id plus its last completion stamp. Completing a
repeating task starts a new cycle, so "every week, Claude checks X" runs once a week.

Claude runs with --output-format stream-json: every step (its text, each tool call with a
one-line summary and, when it comes, the tool's result, the final result) is stored in the
steps table as it happens, which the app's activity feed and /api/events show live. The
prompt has Claude break the job into subtasks under its own task and tick them as it goes.
Alex can reply to a run (POST /api/tasks/{id}/reply): the reply is queued on the run record,
and the poller starts `claude -p --resume <session>` with it in the same unit slot (it counts
against max_parallel, not the reserve); its outcome is handled like a run's.

When the run ends, the result goes into assignee_result and the notes. Claude's last line
says `STATUS: done` or `STATUS: needs-alex` (a watch capture's prompt adds `STATUS: yours`: the
task stays open as Alex's own, unassigned and untagged; the run is done with outcome yours). Done: the task is completed (a repeating
one rolls forward). Needs Alex, or failed `max_attempts` times: the task stays open,
assignee goes to none, tag needs-alex. Either way Alex's phone gets the title and the
first line of the result. A run that died without recording a result (reboot, kill,
timeout) is marked interrupted and retried, resuming its Claude session when the transcript is
still there (a short "you were cut off, carry on" prompt) instead of starting over. An
interruption by a reboot uses no attempt (up to 5 times per run); a reply whose unit died is
requeued once before Alex is told. Assigning a handed-back task to claude again
starts a fresh cycle of attempts. A unit whose state systemd can't report counts as running; one
marked interrupted whose unit turns out to be up is adopted (running again, no attempt used); a
launch that fails waits the retry backoff, and uses no attempt when the unit already runs (todo s4v6).

The session itself (unit, streaming, outcome, replies, Stop) is runner.py's; this module is
the poller and the task side of a run (`Tasks`: the prompt, completing or handing back).

State: the runs table of the store's database (store.py); prompts and output in
~/.local/share/magic-todo/dispatch/logs/. README "Claude tasks" has the rest.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import sys
from pathlib import Path

from . import attachments, brief, chat, chatname, chatwake, coordinator, devices, ops, pace, projstate, readonly, route, runner, share, taskmodel, timing, topics, views, voicereply
from .refs import url as ref_url   # permalinks (#/i/<kind>/<id>, docs/design-panes.md 5)
from .model import (TodoError, ancestors, children, descendants, is_active, is_blocked, is_hidden, is_runnable, open_blockers,
                    path_title, priority_rank)
from .nl import notify, state_dir
# The runner's names stay importable from here (runs_api, server and the tests use them), and
# unit_active / stop_unit / notify are the seams tests replace on this module.
from .runner import (TODO, Gone, deliver as _deliver, end_reply, first_line, log,  # noqa: F401
                     ddir, parse_result, queue_reply, queued_reply, reply_failed, state_lock,
                     stop_unit, tool_summary, unit_active)
from .store import PROJECT_ROOT, Store  # noqa: F401
from .timing import LIFE

UNIT = "todo-dispatch-run"
MODELS = ("sonnet", "haiku", "opus", "fable")
EFFORTS = ("low", "medium", "high", "xhigh", "max")
NEEDS_TAG = "needs-alex"
DEFAULTS = {
    "max_parallel": 3,        # Claude sessions running at once (the app's Settings page edits this)
    "max_attempts": 3,        # per cycle, counting interruptions and failed runs
    "max_runtime": "2h",      # RuntimeMaxSec of the unit
    "permission_mode": "bypassPermissions",
    "model": None,            # None = claude's default; a model:<name> tag overrides
    "effort": None,           # None = claude's own (settings.json, per model); an effort:<level> tag overrides
    # Context at which an unattended session compacts (CLAUDE_CODE_AUTO_COMPACT_WINDOW, runner.claude_env).
    # Opus has a 1M window and never compacted on its own: runs reached 375k, and every turn re-reads
    # all of it. 0 = claude's default (todo v9wm).
    "compact_window": runner.COMPACT_WINDOW,
    **pace.DEFAULTS,          # the weekly pace line (pace.py), display only; no daily cap
    "retry_after_min": 15,    # backoff before retrying a failed run: this, 4x, 16x (15 min, 1 h, 4 h)
    "route": True,            # pick a folder for new top-level tasks that have none (route.py)
    "route_model": route.MODEL,
    # The coordinator (coordinator.py, docs/orchestrator.md "Build plan"). coordinator false: no calls.
    "coordinator": True,
    "coord_review": "on",      # review of a done run: on | shadow (call and record, never apply) | off
    "coord_handback": True,    # also review needs-alex / no-STATUS endings that ask Alex nothing (MTD-eoblin)
    "coord_review_rounds": 1,  # send-backs per run; after them the reviewer accepts, maybe with a follow-up (todo f4nq)
    "coord_model": "haiku",    # MTD-5b74n7 replay: same verdicts as sonnet on 20 of 20 real runs, 1/20 the cost
    "coord_effort": "low",
    # Sizing of a new Claude task before its first run: off | size (MTD-oex446) | split (size, and may also
    # split it into parts, MTD-jc4sr2; under size a task tagged `split` may be split). Off: the 30-task
    # replay (docs/orchestrator.md "Replay result") gave 1 trivial verdict of 30, too timid to be worth a call.
    "coord_intake": "off",
    # Plan first (MTD-qlekld): the intake call may send a task needing real design to a Fable planning
    # subtask first. Off: only a task tagged `plan` is offered it.
    "coord_plan": False,
    "coord_timeout": 90,       # seconds per coordinator call
    # A finished voice task (voice-reply / speak:<room>) is also said where Alex is (voicereply.py,
    # docs/voice.md "Which room"), never in this local-time window (coffee maker alarm, sleep), at this volume.
    # Also read there: speak_auto (True: no room tag -> room with recent motion), speak_presence_min (10),
    # speak_rooms ({HA area: speak room or media_player}, over voicereply.ROOMS).
    "speak_quiet": voicereply.QUIET,
    "speak_volume": voicereply.VOLUME,
    # Follow-through (MTD-zp8btv): an answered `Ask Alex:` ticket that no job or backlog worker picks up
    # gets one coordinator call that may add a Claude task in its project (followup_new). On since the
    # 2026-11-19 live try (docs/orchestrator.md "Live check, follow-through").
    "coord_followup": True,
    # The app's Settings > Lists > Show chores (todo k030): tasks tagged `chore` (views.CHORE_TAG) are left
    # out of the app's lists, Today and calendar while "off". Read by the app only; here because it syncs.
    "show_chores": "off",
    # The app's Settings > Lists > Show subtasks and the list headers' subtask button (todo 49fc): while "off",
    # a task with a parent is left out of the app's lists, Today and calendar (web2/src/lib/query.ts `matches`).
    "show_subtasks": "on",
    "incognito_idle_min": 30,   # an erase-on-leave incognito chat idle this long is erased (chat.sweep)
    "voice_model": "sonnet",   # a new walkie-talkie chat's model (voicechat.py): 11 s turns, not 23 (2026-11-19); "" = default
    "chat_push_after_s": 60,   # a chat turn this long or longer pushes "Claude replied" (chat.py, finish_chat)
    # The self-running Pebble backlog (backlog.py, docs/backlog.md; todo r2rq).
    "backlog": "on",             # on | review (only re-check blocked tickets) | off: the kill switch
    "backlog_per_day": 10,       # tickets started a day, before the usage scaling (backlog.daily_cap)
    "backlog_parallel": 2,       # tickets in flight at once (each project at most one)
    "backlog_review_days": 2,    # how often a project's blocked tickets are re-checked
    "backlog_stale_h": 72,       # an in_progress ticket untouched this long is released
    "backlog_max_tries": 2,      # runs that end leaving the ticket in_progress before giving up
    # The model a ticket session the backlog starts runs on (todo zcm5, docs/quota.md "Backlog on Sonnet"):
    # sonnet | opus | haiku | default (no tag: claude's default, Opus). The judge may put one hard ticket on
    # Opus, and a retry after a failed cheaper run goes to Opus by itself. Tasks Alex assigns and chats
    # are untouched.
    "backlog_model": "sonnet",
    # Sonnet or Opus per task for everything else (todo 6fn9, taskmodel.py, docs/quota.md "Tasks and chats"):
    # auto: the intake call sizes a task trivial | routine (both Sonnet) | hard (default, Opus); chats run on
    # Sonnet; a failed cheap run, or one ending STATUS: needs-opus, goes on on Opus. default: only trivial
    # tasks on Sonnet, chats on the default (the behaviour before). A model: tag on a task always wins.
    "task_model": "auto",
    # The read-only lane (readonly.py, docs/concurrency.md; todo mt9v): a task judged read-only runs beside
    # the job holding its folder instead of waiting; at most readonly_per_folder of them per folder.
    "readonly_lane": "on",
    "readonly_per_folder": readonly.PER_FOLDER,
    "readonly_sandbox": "on",    # run them in bubblewrap with the folder read-only (readonly.wrap, MTD-riuem8)
}
ROUTE_WORKERS = 4   # routing calls at once
RESULT_MAX = 4000   # assignee_result
NOTE_MAX = 1500     # what is appended to the notes per run


def config_path() -> Path:
    return Path(os.environ.get("MAGICTODO_DISPATCH_CONFIG",
                               Path.home() / ".config/magic-todo/dispatch.json"))


def config() -> dict:
    cfg = dict(DEFAULTS)
    path = config_path()
    if path.exists():
        cfg.update(json.loads(path.read_text()))
    return cfg


# What the app's Settings page may change, with the allowed range or choices.
SETTINGS = {
    "max_parallel": (1, 8),
    "max_attempts": (1, 5),
    "model": (None, *MODELS),
    "backlog": ("on", "review", "off"),
    "backlog_per_day": (0, 50),
    "backlog_parallel": (1, 8),
    "backlog_review_days": (1, 30),
    "backlog_model": ("sonnet", "opus", "haiku", "default"),   # todo zcm5
    "task_model": taskmodel.CHOICES,                           # todo 6fn9
    "coord_review": ("on", "shadow", "off"),   # the app's "Review Claude's results" switch (MTD-hw6kd1)
    "coord_intake": ("size", "split", "off"),  # the app's "Size new tasks" switch; split is CLI-only
    "coord_followup": ("on", "off"),           # the app's "Follow up answered Ask Alex tickets" (MTD-t7svgo)
    "show_chores": ("on", "off"),              # the app's "Show chores" (todo k030)
    "show_subtasks": ("on", "off"),            # the app's "Show subtasks" (todo 49fc)
    "readonly_lane": ("on", "off"),            # the read-only lane's kill switch (todo mt9v)
    "readonly_per_folder": (1, 4),
    "readonly_sandbox": ("on", "off"),         # bubblewrap around read-only runs (MTD-riuem8)
}
CHOICES = ("model", "backlog", "backlog_model", "task_model", "coord_review", "coord_intake", "coord_followup", "show_chores", "show_subtasks",
           "readonly_lane", "readonly_sandbox")   # settings whose rule is the list of choices, not a range


def save_settings(changes: dict) -> dict:
    """Validate and merge `changes` into dispatch.json; returns the full config."""
    clean = {}
    for k, v in changes.items():
        if k not in SETTINGS:
            raise TodoError(f"unknown setting {k!r}; one of {', '.join(SETTINGS)}")
        rule = SETTINGS[k]
        if k == "model":
            v = v or None
            if v not in rule:
                raise TodoError(f"model must be one of {', '.join(MODELS)} or empty")
        elif k in CHOICES:
            if v not in rule:
                raise TodoError(f"{k} must be one of {', '.join(rule)}")
        else:
            if isinstance(v, bool) or not isinstance(v, int) or not rule[0] <= v <= rule[1]:
                raise TodoError(f"{k} must be a whole number from {rule[0]} to {rule[1]}")
        clean[k] = v
    path = config_path()
    current = json.loads(path.read_text()) if path.exists() else {}
    current.update(clean)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(current, indent=1) + "\n")
    os.replace(tmp, path)
    return config()

def work_root() -> Path:
    return state_dir() / "work"


LIVE_SCRATCH = Path.home() / ".local/share/magic-todo/work"


def link_scratch_memory(cwd: Path) -> None:
    """A scratch folder's Claude memory is life/'s (todo 3rkw, docs/past-work.md): one-off errands
    are life-level work, and a memory saved in work/<id> would never load again. Only the live
    scratch root (a test's temp one is left alone). A lightweight folder under life/ (a topic folder,
    an area subfolder with no project of its own) shares the memory of the project above it, else
    life/'s (topics.link_memory, todo pq1p). Never raises."""
    try:
        if cwd.parent == LIVE_SCRATCH:
            share.link_memory(Path(LIFE), cwd)
        else:
            topics.link_memory(cwd)
    except OSError as e:
        log(f"memory link {cwd}: {e}")

def task_cwd(tasks: dict, t: dict) -> Path:
    """Where a task runs: its own folder; else, for a subtask, the nearest ancestor's folder
    (or the scratch folder an ancestor's run used), so a follow-up runs where the work is; else a
    scratch folder of its own."""
    for x in [t, *ancestors(tasks, t["id"])]:
        if x["assignee_cwd"]:
            return Path(os.path.expanduser(x["assignee_cwd"]))
        if x is not t and (work_root() / x["id"]).is_dir():
            return work_root() / x["id"]
    return work_root() / t["id"]


# --- several jobs in one project (share.py, docs/parallel-jobs.md) ------------------

def slot_key(cwd: str | Path) -> str:
    """What one job holds: the Sapling repo root of its folder (two tasks in subfolders of one
    repo share a working copy), else the folder itself."""
    root = share.repo_root(str(cwd))
    return str(root) if root else str(cwd)


def run_slot_key(r: dict) -> str:
    return r.get("root") or slot_key(r["cwd"])


def holders(going: list[dict], tasks: dict) -> tuple[dict, dict]:
    """main: slot key -> title of the run holding that main folder; count: slot key -> runs going
    there (main copy and shares). A chat holds neither (docs/chat.md "Priority")."""
    main, count = {}, {}
    for r in going:
        if not r.get("cwd") or chat.is_chat(tasks.get(r["task"])):
            continue
        take(r, main, count)
    return main, count


def take(r: dict, main: dict, count: dict) -> None:
    k = run_slot_key(r)
    if r.get("readonly"):   # beside the folder's job, holding no working copy (readonly.py)
        count[readonly.lane_key(k)] = count.get(readonly.lane_key(k), 0) + 1
        return
    count[k] = count.get(k, 0) + 1
    if not r.get("share"):
        main.setdefault(k, r.get("title") or "another job")


def _busy(title: str, why: str = "one job per folder") -> str:
    return f"Same folder as “{title[:60]}” ({why})"


def place(tasks: dict, t: dict, prev: dict | None, main: dict, count: dict) -> tuple:
    """Where task t's run goes: ("main",), ("share", repo root, share dir) or ("wait", why).
    The main folder when it is free; else, for an opted-in repo with room, a share; a task that
    ran in a share before goes back to it (its session's transcript is keyed on that folder)."""
    cwd = task_cwd(tasks, t)
    k = slot_key(cwd)
    root = share.repo_root(str(cwd))
    cfg = share.settings(root)
    prev_share = prev.get("share") if prev else None
    if prev_share and Path(prev_share).is_dir() and root and str(root) == prev.get("root"):
        cap = cfg["max"] if cfg else share.DEFAULT_MAX
        if count.get(k, 0) >= cap:
            return ("wait", f"Project busy: {count[k]} of {cap} jobs running")
        return ("share", root, Path(prev_share))
    if k not in main:
        return ("main",)
    if not cfg:
        return ("wait", _busy(main[k]))
    if devices.needs(tasks, t["id"]):
        return ("wait", _busy(main[k], "phone and watch work runs only in the main folder"))
    if count.get(k, 0) >= cfg["max"]:
        return ("wait", f"Project busy: {count[k]} of {cfg['max']} jobs running")
    return ("share", root, share.share_dir(root, t["id"]))


def reply_wait(r: dict, main: dict, count: dict) -> str | None:
    """Why a queued reply can't start yet (None: it can). A run in a share resumes there."""
    k = run_slot_key(r)
    if r.get("share"):
        cap = (share.settings(Path(r["root"])) or {}).get("max", share.DEFAULT_MAX)
        return f"Project busy: {count[k]} of {cap} jobs running" if count.get(k, 0) >= cap else None
    return _busy(main[k]) if k in main else None


# --- the read-only lane (readonly.py, docs/concurrency.md; todo mt9v) --------------

JUDGE_RETRY_MIN = 30   # a failed read-only judgment is asked again after this long


def lane_prev_ok(prev: dict | None) -> bool:
    """A cycle may use the lane: never run, run again after a hand-back or Stop, or a read-only run
    being retried. Never one that asked for write access (it waits for the folder)."""
    if prev is None or prev["status"] in ("handed_back", "stopped"):
        return True
    return bool(prev.get("readonly")) and not prev.get("write_needed")


def lane_verdict(t: dict, recs: dict, now: dt.datetime | None = None) -> bool | None:
    """readonly.verdict, with a failed judgment counted as False until JUDGE_RETRY_MIN has passed."""
    v = readonly.verdict(t, recs)
    rec = recs.get(t["id"]) or {}
    if v is None and rec.get("error") and rec.get("seq") == t.get("_seq", rec.get("seq")) and rec.get("at"):
        at = dt.datetime.fromisoformat(rec["at"])
        if (now or dt.datetime.now().astimezone()) - at < dt.timedelta(minutes=JUDGE_RETRY_MIN):
            return False
    return v


def released_subtask(tasks: dict, runs: dict, t: dict, queued: set[str]) -> bool:
    """Subtask t is held only because its nearest Claude ancestor's run is going, and Alex (or anyone)
    added it after that run started, so that run's prompt never listed it (todo s66v holds the rest)."""
    for a in ancestors(tasks, t["id"]):
        if a["assignee"] != "claude":
            continue
        if a["id"] in queued:
            return False
        r = runs.get(cycle_key(a))
        if r and r["status"] in ("running", "finishing", "starting"):
            start = (r.get("starts") or [""])[-1][:19]
            return bool(start) and (t.get("created") or "")[:19] > start
    return False


def lane_room(tasks: dict, t: dict, prev: dict | None, count: dict, cfg: dict) -> bool:
    """Everything but the verdict: the lane is on, t is no chat and needs no device, its cycle may
    use the lane and its folder has fewer than readonly_per_folder read-only runs going."""
    if not readonly.is_on(cfg) or chat.is_chat(t) or devices.needs(tasks, t["id"]) or not lane_prev_ok(prev):
        return False
    k = slot_key(task_cwd(tasks, t))
    return count.get(readonly.lane_key(k), 0) < readonly.per_folder(cfg)


def lane_waiting(tasks: dict, runs: dict, td: dt.date, cfg: dict, intakes: dict,
                 now: dt.datetime | None = None) -> list[dict]:
    """The tasks the lane could start now if they are read-only: queued but waiting on a busy folder,
    or subtasks released_subtask lets go. What readonly_new judges."""
    going = [r for r in runs.values() if r["status"] in ("running", "finishing")
             or (r.get("job") and r["status"] == "starting")]
    main, count = holders(going, tasks)
    args = (tasks, runs, td, cfg["max_attempts"], cfg["retry_after_min"], now)
    queued = candidates(*args, intakes=intakes)
    ids = {t["id"] for t in queued}
    out = [t for t in queued if lane_room(tasks, t, runs.get(cycle_key(t)), count, cfg)
           and place(tasks, t, runs.get(cycle_key(t)), main, count)[0] == "wait"]
    out += [t for t in candidates(*args, hold_subtasks=False, intakes=intakes)
            if t["id"] not in ids and released_subtask(tasks, runs, t, ids)
            and lane_room(tasks, t, runs.get(cycle_key(t)), count, cfg)]
    return out


def readonly_new(store: Store, cfg: dict, td: dt.date, dry_run: bool = False) -> None:
    """Judge the tasks the lane could start (lane_waiting) that have no verdict for this cycle: one
    coordinator call each, several at once, outside the state lock like route_new. Recorded in
    state["readonly"]; the poll's placement reads them."""
    if not readonly.is_on(cfg) or not cfg.get("coordinator", True):
        return
    with state_lock(store) as box:
        st = box["state"]
        runs, recs, intakes = st["runs"], st.get("readonly") or {}, st.get("intake") or {}
        box["state"] = None   # read only
    if runner.quota_block(runs):
        return
    tasks = store.read()
    assign_seq(store, tasks)
    todo = [t for t in lane_waiting(tasks, runs, td, cfg, intakes) if lane_verdict(t, recs) is None]
    stale = [tid for tid in recs if (tasks.get(tid) or {}).get("assignee") != "claude"
             or tasks[tid]["status"] != "open"]
    if stale and not dry_run:   # verdicts of tasks no longer waiting on Claude
        with state_lock(store) as box:
            for tid in stale:
                (box["state"].get("readonly") or {}).pop(tid, None)
    if dry_run:
        for t in todo:
            log(f"would judge read-only {t['id']} {t['title']!r}")
        return
    if not todo:
        return
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(min(ROUTE_WORKERS, len(todo))) as ex:
        decided = list(zip(todo, ex.map(lambda t: readonly.judge(t, tasks, str(task_cwd(tasks, t)), cfg), todo)))
    with state_lock(store) as box:
        recs = box["state"].setdefault("readonly", {})
        for t, rec in decided:
            recs[t["id"]] = rec
            log(f"read-only {t['id']} {t['title'][:60]!r}: {'yes' if rec['read_only'] else 'no'}"
                + (f" ({rec['reason']})" if rec.get("reason") else "") + (f" ERROR {rec['error']}" if rec.get("error") else ""))


def readonly_fields(tasks: dict, t: dict, recs: dict) -> dict:
    """What a read-only run's record carries: the root it may not write, its scratch folder, why."""
    k = slot_key(task_cwd(tasks, t))
    scratch = readonly.scratch_dir(work_root(), t["id"], k)
    scratch.mkdir(parents=True, exist_ok=True)
    return {"readonly": True, "ro_root": k, "scratch": str(scratch), "readonly_why": readonly.reason(t, recs)}


def requeue_write(store: Store, tid: str, r: dict, body: str) -> tuple | None:
    """STATUS: needs-write from a read-only run: queue the cycle again as an ordinary job (it waits for
    the folder, uses no attempt and continues the same session). From any other run it means nothing
    special: handed back like needs-alex."""
    if not r.get("readonly"):
        return hand_back(store, tid, r, body, notify_too=True)
    what = body.rsplit(runner.NEEDS_WRITE, 1)[-1].strip() if runner.NEEDS_WRITE in body else first_line(body)
    r.update(status="interrupted", write_needed=True, write_what=what[:300], readonly_found=body[:3000])
    key = r.get("key") or f"{tid}@{(store.read().get(tid) or {}).get('completed') or 'new'}"
    store.add_step(tid, key, "text",
                   f"Read-only run needs to change files ({what[:200]}): queued again for the folder",
                   {"needs_write": True})
    return None


def requeue_opus(store: Store, tid: str, r: dict, body: str) -> tuple | None:
    """STATUS: needs-opus from a run the dispatcher put on a cheap model (todo 6fn9, taskmodel.py): queue
    the cycle again at once, using no attempt; it resumes the same session on Opus (taskmodel.escalation).
    From a run already on Opus, or on Alex's own model: tag, it is handed back like needs-alex."""
    p = r.get("model_pick") or {}
    if p.get("model") not in taskmodel.CHEAP or p.get("by") == "tag":
        return hand_back(store, tid, r, body, notify_too=True)
    what = body.rsplit(taskmodel.NEEDS_OPUS, 1)[-1].strip() if taskmodel.NEEDS_OPUS in body else first_line(body)
    r.update(status="interrupted", opus_needed=True, opus_what=what[:300])
    key = r.get("key") or f"{tid}@{(store.read().get(tid) or {}).get('completed') or 'new'}"
    store.add_step(tid, key, "text", f"The {p['model']} run asked for Opus ({what[:200]}): continuing on Opus",
                   {"needs_opus": True})
    return None


def share_launch_env(r: dict) -> dict:
    """Make (or refresh) the run's share before it starts; the environment it runs with."""
    root, sh = Path(r["root"]), Path(r["share"])
    share.ensure(root, r["task"])
    cwd = Path(r["cwd"])
    cwd.mkdir(parents=True, exist_ok=True)
    try:
        share.link_memory(root / cwd.relative_to(sh), cwd)
    except (OSError, ValueError) as e:
        log(f"share memory link: {e}")
    return share.run_env(root, sh, r["task"])


def cycle_key(task: dict) -> str:
    return runner.cycle_key(task)


def unit_name(key: str) -> str:
    """One transient unit per run, so several can go at once: todo-dispatch-run-<task id>."""
    return f"{UNIT}-{key.split('@')[0]}"

def launch(key: str, cwd: Path, cfg: dict, mode: str = "_run", env: dict | None = None) -> None:
    """Start the transient unit that runs `todo-dispatch <mode> KEY` (_run or _reply)."""
    unit = unit_name(key)
    # A share holds its own copy of magictodo: the runner itself must import the main copy's (python -m
    # puts the working folder first on sys.path), so it starts there; claude still runs in the share.
    runner.start_unit(unit, PROJECT_ROOT if env and env.get("MTD_SHARE") else cwd, cfg["max_runtime"],
                      ["magictodo.dispatch", mode, key], env=env)
    log(f"started {unit} for {key}{' (reply)' if mode == '_reply' else ''}")


REBOOT_FREE = 5   # reboot interruptions per run that don't use an attempt

# A run unit that dies before claude starts (chat 6dbs) is the dispatcher's fault: its code, environment
# or store. No attempt is used; the run waits 1, 2, 4 ... FAULT_BACKOFF_MAX_MIN minutes between tries and
# is never handed back for it. FAULT_ALERT_COUNT faults within FAULT_ALERT_WINDOW send one alert for the
# dispatcher (at most every FAULT_ALERT_EVERY), not one per job.
FAULT_BACKOFF_MAX_MIN = 30
FAULT_ALERT_COUNT = 3
FAULT_ALERT_WINDOW = dt.timedelta(hours=1)
FAULT_ALERT_EVERY = dt.timedelta(hours=6)


def launch_fault(st: dict, key: str, r: dict, store: Store, pending: list,
                 now: dt.datetime | None = None) -> None:
    """Run `key`'s unit is gone and its runner never started claude: record it as the dispatcher's
    fault (see FAULT_BACKOFF_MAX_MIN), and alert once when they pile up."""
    now = now or dt.datetime.now()
    n = r.get("launch_faults", 0) + 1
    why = runner.unit_tail(r.get("unit", UNIT))
    retry = now + dt.timedelta(minutes=min(FAULT_BACKOFF_MAX_MIN, 2 ** (n - 1)))
    r.update(status="interrupted", launch_fault=True, launch_faults=n, reboot_interrupted=False,
             retry_at=retry.isoformat(timespec="seconds"),
             error="the runner died before claude started" + (f": {why}" if why else ""))
    store.add_step(r["task"], key, "error", f"Could not start: the dispatcher's fault, not the job's (no attempt "
                   f"used). Trying again at {retry:%H:%M}", {"error": "launch_fault", "detail": why, "faults": n})
    log(f"{key}: LAUNCH FAULT {n} (died before claude started: {why or '?'}); retry at {retry:%H:%M}")
    faults = [f for f in st.get("launch_faults") or [] if naive(f["at"]) > now - FAULT_ALERT_WINDOW]
    faults.append({"key": key, "at": now.isoformat(timespec="seconds"), "error": why})
    st["launch_faults"] = faults[-50:]
    last = st.get("launch_fault_alert")
    if len(faults) >= FAULT_ALERT_COUNT and (not last or naive(last) <= now - FAULT_ALERT_EVERY):
        st["launch_fault_alert"] = now.isoformat(timespec="seconds")
        jobs = sorted({f["key"].split("@")[0] for f in faults})
        pending.append((key, (f"Claude jobs can't start: {len(faults)} runs died before claude started in the "
                              f"last hour ({', '.join(jobs)}). Last error: {why or 'unknown'}. They retry by "
                              f"themselves and use no attempts; the dispatcher needs fixing. "
                              f"journalctl --user | grep LAUNCH", "Magic to-do: dispatcher fault")))


# --- selection ---------------------------------------------------------------

def candidates(tasks: dict, runs: dict, td: dt.date, max_attempts: int,
               retry_after_min: float = 0, now: dt.datetime | None = None,
               hold_subtasks: bool = True, intakes: dict | None = None, adb=None) -> list[dict]:
    """Tasks that should run now, oldest first. A cycle with a finished run (done or handed
    back) is never rerun; interrupted ones are, and failed ones after a backoff (retry_after_min,
    then 4x, 16x), until max_attempts. One blocked on the usage limit reruns after the reset,
    without using an attempt. `intakes` (the dispatch state's intake records): split parents and
    parts wait their turn (split_holds). `adb` (a getter of the devices on adb, devices.memo()) holds
    tasks tagged needs-watch / needs-phone until those are there; it is only called when a task needs one."""
    now = now or dt.datetime.now()
    out = []
    for t in tasks.values():
        if t["assignee"] != "claude" or not is_runnable(tasks, t["id"], td) or chat.held(t, now):
            continue   # (a held chat: its files are still uploading)
        if adb and (need := devices.needs(tasks, t["id"])) and not need <= adb():
            continue
        r = runs.get(cycle_key(t))
        if r is None:
            out.append(t)
        elif r["status"] in ("handed_back", "stopped") and r.get("handed_back_seq") != t.get("_seq"):
            out.append(t)   # Alex assigned it to claude again after the hand-back (or his Stop)
        elif r["status"] == "interrupted" and r.get("launch_fault"):
            if not r.get("retry_at") or naive(r["retry_at"]) <= now:
                out.append(t)   # the dispatcher's own fault: after its backoff, using no attempt
        elif r["status"] == "interrupted" and (r["attempts"] < max_attempts or r.get("reboot_interrupted")
                                               or r.get("write_needed")      # (the read-only lane asked for the folder)
                                               or r.get("opus_needed")):     # (a cheap run asked for Opus, todo 6fn9)
            out.append(t)
        elif r["status"] == "failed" and r["attempts"] < max_attempts:
            finished = naive(r["finished"]) if r.get("finished") else now
            wait = runner.retry_delay_min(r["attempts"], retry_after_min)
            if now - finished >= dt.timedelta(minutes=wait) or not r.get("finished"):
                out.append(t)
        elif r["status"] == "blocked" and r.get("quota_until") and naive(r["quota_until"]) <= now:
            out.append(t)
    # Split parents and parts wait their turn. Removed before the subtask hold below, so a held
    # parent is not "queued" there: otherwise parent and parts would wait on each other forever.
    held = split_holds(tasks, intakes or {})
    out = [t for t in out if t["id"] not in held]
    # A subtask Alex added under a Claude task waits while that task is queued or running: the
    # task's run sees it in its prompt and may do it; one left open runs afterwards (todo s66v).
    if hold_subtasks:
        ids = {t["id"] for t in out}
        out = [t for t in out if not (t.get("parent") and parent_job(tasks, runs, t["id"], ids))]
    # a split's parts (added in one transaction, so one `created`) start in their run order
    part_no = {c: i for rec in (intakes or {}).values() for i, c in enumerate((rec or {}).get("children") or [])}
    return sorted(out, key=lambda t: (priority_rank(t.get("priority")), t["created"] or "", part_no.get(t["id"], 0),
                                      t["id"]))


def split_holds(tasks: dict, intakes: dict) -> dict[str, str]:
    """Who waits because of a split (MTD-jc4sr2), task id -> why, from the live tasks and the parts
    recorded in intakes[<parent>]["children"] (in run order), so Alex's edits just work:
    - the parent waits while any of its parts is open and not archived, whoever has it (a part
      handed back to Alex holds it until he answers, completes or archives it);
    - a part waits while an earlier part is open and not archived, unless the split is independent
      and the part's folder allows parallel runs (split_parallel, MTD-qvq3ds): then the parts are
      candidates together and max_parallel, the folder's share cap and quota decide what starts.
    Archiving every part turns the parent back into one job."""
    out: dict[str, str] = {}
    for pid, rec in intakes.items():
        kids = [tasks[c] for c in (rec or {}).get("children") or [] if c in tasks]
        if not kids:
            continue
        live = [c for c in kids if not c["archived"]]
        left = [c for c in live if c["status"] == "open"]
        if left and pid in tasks:
            mine = next((c for c in left if c["assignee"] != "claude"), None)
            out[pid] = (f"Waiting on “{mine['title'][:60]}”: it needs you" if mine else
                        f"After its {len(live)} part{'s' if len(live) != 1 else ''} ({len(left)} left)")
        for i, c in enumerate(live):
            if c["status"] != "open":
                continue
            before = next((e for e in reversed(live[:i]) if e["status"] == "open"), None)
            if before and not split_parallel(tasks, rec, c):
                out[c["id"]] = f"After “{before['title'][:60]}”"
    return out


def split_parallel(tasks: dict, rec: dict, part: dict) -> bool:
    """Whether a split's parts may run side by side (MTD-qvq3ds): the coordinator said they are
    independent (a plan never is) and the part's folder is in a repo opted in to parallel jobs
    (`.todo-parallel.json` with max >= 2, share.settings). A scratch folder never is."""
    rec = rec or {}
    if rec.get("independent") is not True or rec.get("kind") == "plan":
        return False
    return share.settings(share.repo_root(str(task_cwd(tasks, part)))) is not None


def part_of(intakes: dict, tid: str) -> tuple[str, list[str]] | None:
    """(parent id, its part ids in order) when tid is a recorded part of a split, else None."""
    for pid, rec in intakes.items():
        if tid in ((rec or {}).get("children") or []):
            return pid, rec["children"]
    return None


def parent_job(tasks: dict, runs: dict, tid: str, queued: set[str]) -> dict | None:
    """The nearest ancestor of tid that is a Claude job still to run or running, else None."""
    for a in ancestors(tasks, tid):
        if a["assignee"] != "claude":
            continue
        r = runs.get(cycle_key(a))
        if a["id"] in queued or (r and r["status"] in ("running", "finishing", "starting")):
            return a
    return None


SLOW_SETTINGS_S = 3.0   # a settings_view slower than this logs its phases to the journal (MTD-4w3jqx)


def settings_view(store: Store) -> dict:
    """GET /api/settings: pace, usage, the settings and their limits, what runs and waits now."""
    import time
    from . import quota, usage
    marks = [("start", time.monotonic())]

    def mark(name: str):
        marks.append((name, time.monotonic()))
    cfg = config()
    # read once for all three parts (MTD-7r1zgu), reusing the dicts of rows unchanged since the last
    # view (MTD-tclcet): nothing below changes a task or run, so they are shared, read-only
    runs = timing.shared_runs(store); mark("runs")
    tasks = timing.shared_tasks(store); mark("tasks")
    us = usage.state(cfg=cfg); mark("usage")
    pc = pace.state(cfg); mark("pace")
    hist = usage.history(us); mark("history")
    qs = quota.status(store, us=us, tasks=tasks, runs=runs); mark("quota")
    waiting = wait_reasons(store, cfg, tasks=tasks, runs=runs); mark("waiting")   # task id -> why its job has not started
    out = {"pace": pc, "usage": {**us, "history": hist}, "quota": qs,
           "settings": {**{k: cfg[k] for k in SETTINGS},   # the two coordinator modes as their effective value
                        "coord_review": review_mode(cfg), "coord_intake": intake_mode(cfg),
                        "coord_followup": "on" if followup_on(cfg) else "off"},
           "limits": {k: list(v) for k, v in SETTINGS.items()},
           "running": [{"task": r["task"], "title": r["title"], "started": r["starts"][-1]}
                       for r in runs.values() if r["status"] == "running"],
           "waiting": waiting,
           "launches_today": launches_on(runs, dt.date.today())}
    mark("rest")
    total = marks[-1][1] - marks[0][1]
    if total > SLOW_SETTINGS_S:
        # a rare 10-12 s view while other routes stayed fast (2026-11-27 01:38): name the phase that waited
        parts = " ".join(f"{n}={b - a:.2f}" for (_, a), (n, b) in zip(marks, marks[1:]))
        print(f"slow settings_view {total:.1f}s: {parts}", file=sys.stderr, flush=True)
    return out


def wait_reasons(store: Store, cfg: dict | None = None, td: dt.date | None = None,
                 now: dt.datetime | None = None, tasks: dict | None = None, runs: dict | None = None) -> dict[str, str]:
    """Why each queued Claude job (or queued reply) has not started, by task id: the app's Queued
    rows show it instead of a bare "Queued". Mirrors _poll_locked's checks, read-only.
    A task hidden by its own hide_until is left out (the app shows "Starts <date>")."""
    cfg = cfg or config()
    td = td or views.today()
    now = now or dt.datetime.now()
    runs = store.runs() if runs is None else runs
    tasks = store.read() if tasks is None else tasks
    going = [r for r in runs.values() if r["status"] in ("running", "finishing")
             or (r.get("job") and r["status"] == "starting")]
    main, count = holders(going, tasks)   # a chat never holds a folder
    full = len(going) >= int(cfg["max_parallel"])
    from . import quota as quota_mod
    held = quota_mod.managed_hold(now.astimezone(), runs=runs)   # out of usage or the 90% reserve (quota.py)
    qstate = quota_mod.load()
    intakes = store.dispatch_meta("intake", {}) or {}
    split = split_holds(tasks, intakes)
    adb = devices.memo()
    args = (tasks, runs, td, cfg["max_attempts"], cfg["retry_after_min"], now)
    queued = {t["id"] for t in candidates(*args, hold_subtasks=False, intakes=intakes, adb=adb)}
    # what the devices alone hold back: queued without the gate, not with it
    devwait = {}
    for t in candidates(*args, hold_subtasks=False, intakes=intakes):
        if t["id"] not in queued and (miss := devices.needs(tasks, t["id"]) - adb()):
            devwait[t["id"]] = (f"Waiting for {devices.label(miss)} on wireless debugging (adb)"
                                + (" and unused for 2 min" if "phone" in miss else ""))
    after = {tid: up for tid in queued if (up := parent_job(tasks, runs, tid, queued))}
    ro_recs = store.dispatch_meta("readonly", {}) or {}   # the read-only lane's verdicts (readonly_new)
    lane_on = readonly.is_on(cfg)

    def slot(busy: str | None, exempt: bool, is_chat: bool = False, tid: str | None = None) -> str:
        if busy and not is_chat:
            return busy
        if exempt:
            if q := quota_mod.gate(exempt=True, runs=runs, now=now.astimezone()):
                return q[0].upper() + q[1:]
        elif q := (held or quota_mod.held_by_trip(task=tid, tasks=tasks, s=qstate)):
            return q[0].upper() + q[1:]
        if full:
            return f"Session limit: {len(going)} of {cfg['max_parallel']} Claude jobs running (Settings)"
        return "Starting…"

    out = {}
    for key, r in runs.items():
        if r.get("job") or not queued_reply(r) or r["status"] in ("running", "finishing") or not r.get("session_id"):
            continue   # (no session: a message sent before the first turn had one waits for that turn, todo szs8)
        out[r["task"]] = "Your reply · " + (WRAPPING_UP if unit_active(unit_name(key)) else
                                            slot(reply_wait(r, main, count), True, chat.is_chat(tasks.get(r["task"]))))
    for t in tasks.values():
        if t["assignee"] != "claude" or t["status"] != "open" or t["archived"] or t["id"] in out:
            continue
        r = runs.get(cycle_key(t))
        if r and r["status"] in ("running", "finishing"):
            continue
        if not is_runnable(tasks, t["id"], td):
            ups = ancestors(tasks, t["id"])
            if any(a["archived"] for a in ups):
                out[t["id"]] = "Won't start: it is under an archived task"
            elif any(is_hidden(a, td) for a in ups):
                out[t["id"]] = "Starts when the task it is under shows again"
            elif not is_hidden(t, td) and is_blocked(tasks, t["id"]):
                waits = [b["title"] for x in [t, *ups] for b in open_blockers(tasks, x["id"])]
                out[t["id"]] = "Starts when this is done: " + ", ".join(waits[:3])
            continue
        if t["id"] in devwait:
            out[t["id"]] = devwait[t["id"]]
        elif t["id"] in split:
            out[t["id"]] = split[t["id"]]
        elif t["id"] in after:
            lane = (lane_on and released_subtask(tasks, runs, t, queued - {t["id"]})
                    and lane_room(tasks, t, r, count, cfg))
            v = lane_verdict(t, ro_recs) if lane else False
            if v:
                out[t["id"]] = "Read-only, beside its parent's job: " + slot(None, pace.EXEMPT_TAG in t["tags"], False, t["id"])
            else:
                out[t["id"]] = (f"After “{after[t['id']]['title'][:60]}”: that job may do it"
                                + (" (checking whether it only reads)" if v is None else ""))
        elif t["id"] in queued:
            ch = chat.is_chat(t)
            where = place(tasks, t, r, main, count)
            busy = where[1] if where[0] == "wait" else None
            if busy and not ch and lane_room(tasks, t, r, count, cfg):
                v = lane_verdict(t, ro_recs)
                if v:
                    busy = None   # it starts in the read-only lane (readonly.py)
                elif v is None:
                    busy += " · checking whether it only reads"
            out[t["id"]] = slot(busy, ch or pace.EXEMPT_TAG in t["tags"], ch, t["id"])
            if busy is None and where[0] == "wait":
                out[t["id"]] = "Read-only, beside the folder's job: " + out[t["id"]]
        elif r and r["status"] == "failed" and r["attempts"] < cfg["max_attempts"] and r.get("finished"):
            at = naive(r["finished"]) + dt.timedelta(minutes=runner.retry_delay_min(r["attempts"], cfg["retry_after_min"]))
            out[t["id"]] = f"Trying again at {at:%H:%M}"
        elif r and r["status"] == "interrupted" and r.get("launch_fault") and r.get("retry_at"):
            out[t["id"]] = f"Could not start (the dispatcher's fault, not the job's); trying again at {naive(r['retry_at']):%H:%M}"
        elif r and r["status"] == "blocked":
            out[t["id"]] = f"Plan usage limit until {r.get('quota_until') or '?'}"
    return out


def naive(stamp: str) -> dt.datetime:
    """An ISO time as a naive local datetime (run records hold both kinds)."""
    t = dt.datetime.fromisoformat(stamp)
    return t.astimezone().replace(tzinfo=None) if t.tzinfo else t


def launches_on(runs: dict, day: dt.date) -> int:
    """Dispatch's launches that day (job runs count against their own max_per_day)."""
    d = day.isoformat()
    return sum(1 for r in runs.values() if not r.get("job") for s in r.get("starts", []) if s.startswith(d))


def poll(dry_run: bool = False, *, store: Store | None = None) -> int:
    cfg = config()
    store = store or Store()
    td = views.today()
    started: list[tuple] = []   # (key, cwd) for a run, (key, cwd, "_reply") for a reply
    pending: list[tuple[str, tuple]] = []   # notifications, sent once the state is committed
    if cfg.get("route", True):
        route_new(store, cfg, td, dry_run)   # outside the state lock: it waits on claude
    intake_new(store, cfg, td, dry_run)      # likewise
    try:
        readonly_new(store, cfg, td, dry_run)    # likewise: may a task waiting on a busy folder run beside it (todo mt9v)
    except Exception as e:   # noqa: BLE001 - never stops the poll
        log(f"read-only judging failed: {type(e).__name__}: {e}")
    try:
        followup_new(store, cfg, dry_run)    # likewise: answered Ask Alex tickets (MTD-zp8btv)
    except Exception as e:   # noqa: BLE001 - never stops the poll
        log(f"follow-up failed: {type(e).__name__}: {e}")
    if not dry_run:
        try:
            from . import quota
            for trip in quota.sweep(store):          # runaway spend: pause that task or job, ask Alex once
                log(f"quota: {trip['key']} paused for approval: {trip['why']}")
        except Exception as e:   # noqa: BLE001 - never stops the poll
            log(f"quota sweep failed: {type(e).__name__}: {e}")
    if not dry_run:
        try:
            chat.sweep(store)                    # incognito chats idle past their keep time or incognito_idle_min are erased
        except Exception as e:   # noqa: BLE001 - never stops the poll
            log(f"incognito sweep failed: {type(e).__name__}: {e}")
    if not dry_run and cfg.get("route", True):
        try:
            from . import chatmove
            chatmove.sweep(store, cfg)           # chats still in scratch (walkie-talkie, a failed route) move to their topic's folder (todo pq1p)
        except Exception as e:   # noqa: BLE001 - never stops the poll
            log(f"chat refile failed: {type(e).__name__}: {e}")
    if not dry_run and cfg.get("name_chats", True):
        try:
            chatname.name_new(store)             # a chat's first line becomes a short description (todo pne2)
        except Exception as e:   # noqa: BLE001 - never stops the poll
            log(f"chat naming failed: {type(e).__name__}: {e}")
    if not dry_run:
        try:
            land_shares(store)                   # extra jobs' commits go back to the main copy (share.py)
        except Exception as e:   # noqa: BLE001 - never stops the poll
            log(f"land failed: {type(e).__name__}: {e}")
        try:
            projstate.due(store)                 # State refreshes left waiting (a crash, a failed or held try)
        except Exception as e:   # noqa: BLE001 - never stops the poll
            log(f"state refresh check failed: {type(e).__name__}: {e}")
    with state_lock(store) as box:
        _poll_locked(store, box, cfg, td, dry_run, started, pending)
    for key, note in pending:
        deliver(store, key, note)
    rc = 0
    now_runs = store.runs() if started else {}
    for key, cwd, *mode in started:
        try:
            r = now_runs.get(key) or {}
            if r.get("share"):
                launch(key, cwd, cfg, *mode, env=share_launch_env(r))
            else:
                launch(key, cwd, cfg, *mode)
        except Exception as e:
            if mode and reply_launch_failed(store, key, e):
                log(f"reply {key}: its unit is still running; requeued ({e})")
                continue
            if not mode:
                launch_failed(store, key, e)
            log(f"launch failed: {e}")
            rc = 1
    return rc


WRAPPING_UP = "Starts when Claude's last turn finishes wrapping up"


def reply_launch_failed(store: Store, key: str, e: Exception) -> bool:
    """A reply whose unit could not be started. When the run's unit is still there (its last turn's
    runner wrapping up: "Unit ... already exists"), the reply goes back in the queue and starts on a
    later poll; True. Otherwise it fails and Alex is told to send it again; False. Before todo eet8
    every such reply failed ("Reply not answered: launch: ..."): a chat reply sent within a minute or
    two of Claude's answer was lost."""
    if not unit_active(unit_name(key)):
        reply_failed(store, key, f"launch: {e}")
        return False
    with state_lock(store) as box:
        r = box["state"]["runs"][key]
        rep = next((x for x in r.get("replies", []) if x["id"] == r.get("reply_running")), None)
        if rep:
            rep["status"] = "queued"
            rep.pop("started", None)
        r.pop("reply_running", None)
        r["status"] = r.pop("status_before_reply", None) or "done"
    return True


def launch_failed(store: Store, key: str, e: Exception) -> None:
    """A run whose unit could not be started: failed, retried after the usual backoff (`finished`
    is set; without it the next poll, seconds later, tried again: todo s4v6). When the unit is
    there and running ("already exists"), the failure is not the run's: no attempt is used."""
    busy = unit_active(unit_name(key))
    with state_lock(store) as box:
        r = box["state"]["runs"][key]
        r.update(status="failed", error=f"launch: {e}" + (" (its unit is still running)" if busy else ""),
                 finished=dt.datetime.now().isoformat(timespec="seconds"))
        if busy:
            r["attempts"] = max(0, r["attempts"] - 1)


LAND_DAYS = 7        # a share run's commits are landed (and retried) for this long after it ends
LAND_ASK_HOURS = 24    # landing waiting on the main copy's uncommitted files this long: tell Alex


def land_shares(store: Store, now: dt.datetime | None = None) -> list[tuple[str, dict]]:
    """Land the commits of every finished share run on its main copy (share.land). A rebase
    conflict queues a reply asking that session to rebase; a land blocked by uncommitted files in
    the main copy is retried every poll and, after a day, noted on the task for Alex."""
    now = now or dt.datetime.now()
    out = []
    for key, r in store.runs().items():
        if (not r.get("share") or r.get("job") or r["status"] in ("running", "finishing", "starting")
                or queued_reply(r) or not (Path(r["share"]) / ".sl").is_dir()):
            continue
        if r.get("finished") and naive(r["finished"]) < now - dt.timedelta(days=LAND_DAYS):
            continue
        sh, root = Path(r["share"]), Path(r["root"])
        try:
            here = share.whereami(sh)
        except Exception:   # noqa: BLE001
            continue
        last = r.get("land") or {}
        if last.get("checked") == here and last.get("status") in ("landed", "nothing", "conflict"):
            continue
        res = share.land(root, sh)
        out.append((key, res))
        rec = {**res, "checked": res.get("node") or here, "at": share.stamp()}
        if res["status"] == "waiting":
            rec["since"] = last.get("since") if last.get("status") == "waiting" else rec["at"]
            rec["told"] = last.get("told") if last.get("status") == "waiting" else None
        with state_lock(store) as box:
            rr = box["state"]["runs"].get(key)
            if rr is None:
                continue
            rr["land"] = rec
            if res["status"] == "landed":
                n = len(res["commits"])
                store.add_step(r["task"], key, "text", f"Landed {n} commit{'s' if n != 1 else ''} on the main copy "
                               f"({root.name}): " + "; ".join(res["commits"])[:300], {"land": rec})
            elif res["status"] in ("conflict", "error") and last.get("status") != res["status"]:
                store.add_step(r["task"], key, "error", f"Landing on the main copy: {res['status']} "
                               f"({', '.join(res.get('files') or []) or res.get('why', '')})"[:300], {"land": rec})
            elif (res["status"] == "waiting" and not rec["told"]
                  and naive(rec["since"]) < now - dt.timedelta(hours=LAND_ASK_HOURS)):
                rec["told"] = rec["at"]
                note = (f"Claude's commits from {sh} could not land on {root} for a day: "
                        f"{rec['why']} ({', '.join(res['files'])}). Commit or revert those files there.")
                t = store.read().get(r["task"])
                if t:
                    with store.transaction("claude") as txn:
                        ops.edit(txn, r["task"], notes=add_note(t["notes"], note))
        log(f"land {key}: {res['status']} {res.get('why', '')[:120]}")
        if res["status"] == "landed":
            try:   # the project's State doc is rewritten from these commits (projstate.py, MTD-eo2dia)
                projstate.queue(store, root, run=key, task=r["task"], title=r.get("title"),
                                result=r.get("result"), commits=res["commits"])
            except Exception as e:   # noqa: BLE001 - never stops the landing
                log(f"land {key}: could not queue the State refresh: {type(e).__name__}: {e}")
        if res["status"] == "conflict":
            try:
                runner.queue_reply(store, r["task"], share.conflict_reply(res, sh))
            except TodoError as e:
                log(f"land {key}: could not ask the session to rebase: {e}")
    return out


def _poll_locked(store: Store, box: dict, cfg: dict, td: dt.date, dry_run: bool,
                 started: list, pending: list) -> None:
    """The part of a poll that runs inside the state transaction: fills `started` with the
    runs to launch and `pending` with notifications to send afterwards."""
    st = box["state"]
    runs = st["runs"]
    if not dry_run and any(r.get("job") for r in runs.values()):
        from . import jobrun
        for key in jobrun.reconcile(store, runs):   # job runs whose unit died; they share max_parallel
            log(f"{key}: interrupted")
    for key, r in runs.items():
        if r.get("job"):
            continue
        # A run from before per-run units has no "unit": it used the shared name.
        if r["status"] == "running" and not r.get("stopping") and not unit_active(r.get("unit", UNIT)):
            # the unit is gone without the runner recording a result
            rep = next((x for x in r.get("replies", []) if x["id"] == r.get("reply_running")), None)
            if rep and not rep.get("retried"):
                # once: requeue the same reply (resumed with the same text); the next failure is final
                rep.update(status="queued", retried=True)
                r.pop("reply_running", None)
                r["status"] = r.pop("status_before_reply", None) or "done"
                store.add_step(r["task"], key, "text", "The reply's run stopped without finishing "
                               "(reboot, kill or time limit): trying it once more",
                               {"reply": rep["id"], "retry": True}, turn=r["replies"].index(rep) + 1)
            elif r.get("reply_running"):
                end_reply(store, key, r, "failed", "the reply's run stopped without finishing "
                          "(reboot, kill or time limit)")
                pending.append((key, (f"Your reply to Claude was not answered: the run stopped. "
                                      f"Send it again.", f"Claude: {r['title']}")))
            elif "claude_started" in r and not r["claude_started"]:
                launch_fault(st, key, r, store, pending)
            else:
                # A reboot after the run started is not the run's fault: no attempt is used (at most
                # REBOOT_FREE times, so a run that itself crashes the machine can't loop).
                rebooted = runner.rebooted_since((r.get("starts") or [None])[-1]) and r.get("reboots", 0) < REBOOT_FREE
                r["status"] = "interrupted"
                if rebooted:
                    r["reboots"] = r.get("reboots", 0) + 1
                r["reboot_interrupted"] = rebooted
                store.add_step(r["task"], key, "error", "The run stopped without finishing "
                               "(reboot, kill or time limit)" if not rebooted else
                               "The run stopped without finishing (the machine rebooted)",
                               {"error": "interrupted", **({"reboot": True} if rebooted else {})})
            log(f"{key}: interrupted")
    # job runs (todo job run) share max_parallel; one being started counts too
    going = [r for r in runs.values() if r["status"] == "running" or (r.get("job") and r["status"] == "starting")]
    tasks = store.read()
    assign_seq(store, tasks)
    for k in list(st.get("early") or {}):   # messages for a chat erased or taken from Claude before it started
        if (tasks.get(k.split("@")[0]) or {}).get("assignee") != "claude":
            del st["early"][k]
            log(f"{k}: dropped messages sent before its first turn (no longer Claude's)")
    adb = devices.memo()
    todo = candidates(tasks, runs, td, cfg["max_attempts"], cfg["retry_after_min"], intakes=st.get("intake") or {},
                      adb=adb)
    if cfg.get("route", True):
        # Made after this poll's route_new read the tasks: it is routed on the next poll (the add poked
        # one), not started in scratch now. Before todo pq1p, 5 chats in a week skipped routing this way.
        unrouted = {t["id"] for t in needs_route(tasks, runs, st.get("routes") or {}, td)}
        todo = [t for t in todo if t["id"] not in unrouted]
    if not dry_run and any("watch" in devices.needs(tasks, t["id"])
                           for t in candidates(tasks, runs, td, cfg["max_attempts"], cfg["retry_after_min"],
                                               hold_subtasks=False, intakes=st.get("intake") or {})
                           if t not in todo) and "watch" not in adb():
        devices.nudge_watch()   # detached; at most every 10 minutes
    # A read-only subtask added under a Claude job after its run started need not wait for it (todo mt9v):
    # it may start in the read-only lane only (lane_only), never as a writer beside its parent.
    ro_recs = st.get("readonly") or {}
    lane_only = set()
    if readonly.is_on(cfg):
        ids = {t["id"] for t in todo}
        for t in candidates(tasks, runs, td, cfg["max_attempts"], cfg["retry_after_min"], hold_subtasks=False,
                            intakes=st.get("intake") or {}, adb=adb):
            if t["id"] not in ids and released_subtask(tasks, runs, t, ids) and lane_verdict(t, ro_recs):
                todo.append(t)
                lane_only.add(t["id"])
    exhausted = [t for t in tasks.values()
                 if t["assignee"] == "claude" and is_runnable(tasks, t["id"], td)
                 and runs.get(cycle_key(t), {}).get("status") in ("failed", "interrupted")
                 and runs[cycle_key(t)]["attempts"] >= cfg["max_attempts"]
                 and not runs[cycle_key(t)].get("reboot_interrupted")
                 and not runs[cycle_key(t)].get("launch_fault")
                 and not runs[cycle_key(t)].get("opus_needed")
                 and not runs[cycle_key(t)].get("write_needed")]
    if dry_run:
        for t in todo:
            log(f"would dispatch {t['id']} {t['title']!r}")
        box["state"] = None
        return
    for t in exhausted:   # a run interrupted on its last attempt: give it back now
        r = runs[cycle_key(t)]
        note = hand_back(store, t["id"], r, f"Gave up after {r['attempts']} attempts that died or failed "
                         f"(last: {r.get('error') or r['status']}). Logs: {ddir() / 'logs'}", notify_too=True)
        pending.append((cycle_key(t), note))
    chatwake.wake(store, runs, store.read(), str(TODO))   # chats hear how the jobs they filed went (todo 94rw)
    # A reply continues a session, so it waits until its run has one, and while the run's own turn is
    # due again (a retry or resume: the new record takes the reply over, take_early; todo szs8).
    again = {t["id"] for t in todo}
    replies = [k for k, r in runs.items() if queued_reply(r) and r["status"] not in ("running", "finishing")
               and not r.get("job") and r.get("session_id") and r["task"] not in again]
    if not todo and not replies:
        return
    free = max(0, int(cfg["max_parallel"]) - len(going))
    if not free:
        log(f"{len(going)} of {cfg['max_parallel']} running; {len(todo) + len(replies)} waiting")
        return
    # A chat neither waits on nor holds a folder (docs/chat.md "Priority"); it still takes a slot.
    main, count = holders(going, tasks)   # what the running jobs hold (share.py for several per project)
    for key in replies:   # Alex is waiting on these: they go first. No daily cap: he asked.
        if len(started) >= free:
            return
        r = runs[key]
        talk = chat.is_chat(tasks.get(r["task"]))
        if not talk and reply_wait(r, main, count):
            continue
        if unit_active(unit_name(key)):
            continue   # its last turn's runner is still wrapping up (billing, State): same unit name (todo eet8)
        rep = queued_reply(r)
        rep.update(status="running", started=dt.datetime.now().isoformat(timespec="seconds"))
        r.update(status_before_reply=r["status"], status="running", reply_running=rep["id"],
                 unit=unit_name(key))
        log(f"reply {key} {chat.shown_title(tasks.get(r['task']), r['title'])!r}")
        started.append((key, Path(r["cwd"]), "_reply"))
        r.pop("readonly", None)   # a reply is an ordinary writer: it waited for the folder (reply_wait)
        if not talk:
            take(r, main, count)
    # Quota policy is quota.py's: out of usage, the 90% reserve, runaway pauses. Exempt from the reserve and
    # the runaway pause: what Alex asked for directly (a chat, tag `now`; his replies above).
    from . import quota as quota_mod
    quota = runner.quota_block(runs)
    held = None if quota else quota_mod.managed_hold(runs=runs)
    qstate = quota_mod.load()
    if held and todo:
        waiting = [t for t in todo if pace.EXEMPT_TAG not in t["tags"] and not chat.is_chat(t)]
        if waiting and st.get("pace_noted") != held[:40]:
            st["pace_noted"] = held[:40]
            log(f"{held}; {len(waiting)} waiting")
    elif not held:
        st.pop("pace_noted", None)
    if quota and todo:   # the plan is out of usage: starting a run would only fail
        if st.get("quota_noted") != quota:
            st["quota_noted"] = quota
            log(f"usage limit reached until {quota}; {len(todo)} waiting")
        todo = []
    todo.sort(key=lambda t: not chat.is_chat(t))   # chats first (stable): Alex is waiting on them
    for t in todo:
        if len(started) >= free:
            break
        talk = chat.is_chat(t)
        if not talk and pace.EXEMPT_TAG not in t["tags"] and (
                held or quota_mod.held_by_trip(task=t["id"], tasks=tasks, s=qstate)):
            continue   # waits on quota.py (reserve or a runaway pause); the status line says why
        key = cycle_key(t)
        cwd = task_cwd(tasks, t)
        prev = runs.get(key)
        after_write = bool(prev and prev["status"] == "interrupted" and prev.get("write_needed"))
        if after_write and unit_active(prev.get("unit") or unit_name(key)):
            continue   # the read-only turn's runner is still wrapping up (billing): same unit name
        if prev and prev["status"] == "interrupted" and unit_active(prev.get("unit") or unit_name(key)):
            adopt(store, key, prev)   # read as gone, but its unit is up: it never stopped (todo s4v6)
            if not talk:
                take(prev, main, count)
            free -= 1
            continue
        where = ("main",) if talk else ("wait",) if t["id"] in lane_only else place(tasks, t, prev, main, count)
        lane = {}
        if where[0] == "wait":
            # Two sessions in one working copy would step on each other; it waits, unless it only reads
            # (readonly.py): then it runs beside the job holding the folder.
            if not (lane_room(tasks, t, prev, count, cfg) and lane_verdict(t, ro_recs)):
                continue
            lane = readonly_fields(tasks, t, ro_recs)
        shared = {}
        if where[0] == "share":   # the project is busy and opted in: its own working copy (share.py)
            root, sh = where[1], where[2]
            shared = {"share": str(sh), "root": str(root)}
        fresh = prev is None or prev["status"] in ("handed_back", "stopped")
        after_quota = not fresh and prev["status"] == "blocked"   # the usage limit: no attempt used
        after_reboot = not fresh and prev["status"] == "interrupted" and bool(prev.get("reboot_interrupted"))
        after_fault = not fresh and prev["status"] == "interrupted" and bool(prev.get("launch_fault"))
        after_opus = not fresh and prev["status"] == "interrupted" and bool(prev.get("opus_needed"))
        attempts = 1 if fresh else prev["attempts"] + (0 if after_quota or after_reboot or after_fault
                                                       or after_write or after_opus else 1)
        starts = [] if fresh else prev.get("starts", [])
        # Continue the cut-off session rather than redo its work, when it can be loaded. After the read-only
        # lane only in the folder it ran in (a session's transcript is keyed on its folder).
        sid = None if fresh else prev.get("session_id")
        resume = sid if (sid and prev["status"] in ("interrupted", "blocked") and not prev.get("resume_failed")
                         and runner.transcript_exists(sid) and not (after_write and shared)) else None
        if after_write:
            lane = {"after_readonly": prev.get("write_what") or "",
                    **({} if resume else {"readonly_found": prev.get("readonly_found") or ""})}
        cwd.mkdir(parents=True, exist_ok=True)
        link_scratch_memory(cwd)
        if shared:
            cwd = share.run_cwd(cwd, Path(shared["root"]), Path(shared["share"]))
        if NEEDS_TAG in t["tags"]:   # Alex gave it back to claude
            with store.transaction("claude") as txn:
                ops.edit(txn, t["id"], tags=[g for g in t["tags"] if g != NEEDS_TAG])
        routed = run_route(t, prev, fresh, st.get("routes") or {})
        picked = taskmodel.pick(t, cfg, chat=talk, intake=(st.get("intake") or {}).get(t["id"]),
                                escalate=taskmodel.escalation(prev))   # todo 6fn9
        carried = runner.take_early(st, key, prev)   # messages sent before this turn had a session (todo szs8)
        runs[key] = {"task": t["id"], "title": chat.shown_title(t), "status": "running", "attempts": attempts,
                     "starts": [*starts, dt.datetime.now().isoformat(timespec="seconds")],
                     "cwd": str(cwd), "unit": unit_name(key),
                     "completed_at_dispatch": t["completed"], "seq": t.get("_seq"),
                     **({"again": True} if not fresh else {}),
                     **({"reboots": prev["reboots"]} if not fresh and prev.get("reboots") else {}),
                     "claude_started": None,   # the runner sets it; a death while None is launch_fault()
                     **({"launch_faults": prev["launch_faults"]} if after_fault else {}),
                     **({"resumed_from": resume, "session_id": resume} if resume else {}),
                     **({"route": routed} if routed else {}),
                     "model_pick": picked,
                     **({"incognito": True} if chat.is_incognito(t) else {}),
                     **({"replies": carried} if carried else {}), **shared, **lane}
        log(f"dispatch {key} {chat.shown_title(t)!r} (attempt {attempts}{', resuming ' + resume[:8] if resume else ''}"
            f", on {picked['model'] or 'the default'}: {picked['why']}"
            f"{', read-only beside the folder job' if lane.get('readonly') else ''})")
        started.append((key, cwd))
        if not talk:
            take(runs[key], main, count)


def adopt(store: Store, key: str, r: dict) -> None:
    """Take back a run marked interrupted whose unit is still running: it is `running` again, with
    no attempt used, and its runner records the result as usual when it ends."""
    r["status"] = "running"
    for k in ("reboot_interrupted", "error", "finished", "launch_fault", "retry_at"):
        r.pop(k, None)
    store.add_step(r["task"], key, "text", "The run was still going after all: carried on with it",
                   {"adopted": True})
    log(f"{key}: still running, adopted")


# --- routing: where a new task runs (route.py) ----------------------------------

def needs_route(tasks: dict, runs: dict, routes: dict, td: dt.date) -> list[dict]:
    """Tasks to route: assigned to claude, top-level, no folder, active, never routed and never run. A
    walkie-talkie chat (chat.voice) is not routed: the routing call costs ~7 s he would stand waiting."""
    ran = {r["task"] for r in runs.values() if not r.get("job")}
    return [t for t in tasks.values()
            if t["assignee"] == "claude" and t["parent"] is None and not t["assignee_cwd"]
            and not (t.get("chat") or {}).get("voice")
            and t["id"] not in routes and t["id"] not in ran and is_active(tasks, t["id"], td)]


def route_new(store: Store, cfg: dict, td: dt.date, dry_run: bool = False) -> None:
    """Route the tasks that need it (route.route, one claude call each, several at once), then
    record each decision and apply it. Runs before the poll's state transaction, so it never
    holds the database while claude thinks; a failed call is decision "none" (scratch)."""
    with state_lock(store) as box:
        st = box["state"]
        runs, routes = st["runs"], st.get("routes") or {}
        box["state"] = None   # read only
    if runner.quota_block(runs):
        return   # out of usage: the call would fail, and nothing can run anyway
    todo = needs_route(store.read(), runs, routes, td)
    if dry_run:
        for t in todo:
            log(f"would route {t['id']} {t['title']!r}")
        return
    if not todo:
        return
    model = cfg.get("route_model") or route.MODEL
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(min(ROUTE_WORKERS, len(todo))) as ex:
        decided = list(zip(todo, ex.map(lambda t: route.route(t, model), todo)))
    with state_lock(store) as box:
        st = box["state"]
        routes = st.setdefault("routes", {})
        for t, rec in decided:
            if t["id"] in routes:
                continue   # another poll got there first
            routes[t["id"]] = rec
            applied = apply_route(store, t["id"], rec, st["runs"])
            msg = f"route {t['id']} {t['title']!r}: {rec.get('rel') or rec['decision']}"
            if rec.get("reason"):
                msg += f" ({rec['reason']})"
            if rec.get("error"):
                msg += f" ERROR {rec['error']}"
            if not applied:
                msg += " (not applied: the task changed meanwhile)"
            log(msg)


def apply_route(store: Store, tid: str, rec: dict, runs: dict) -> bool:
    """Put a routing decision on the task, unless it changed while claude was deciding (given a
    folder, taken from Claude, or already run). existing: the folder plus a note saying why;
    new: a note (the run's prompt does the rest, see run_route); topic (a chat): the new topic folder is
    made (topics.make) and set like existing; none: nothing."""
    if rec["decision"] == "none":
        return True
    with store.transaction("claude") as txn:
        t = txn.tasks.get(tid)
        if (t is None or t["assignee"] != "claude" or t["assignee_cwd"] or t["parent"]
                or any(r["task"] == tid for r in runs.values() if not r.get("job"))):
            return False
        why = f": {rec['reason']}" if rec.get("reason") else ""
        if rec["decision"] == "topic":   # a chat on a topic with no folder yet (todo pq1p): make it
            try:
                topics.make(rec["rel"], rec.get("about") or "", tid)
            except OSError as e:
                log(f"route {tid}: could not make topic folder life/{rec['rel']}: {e}")
                return True   # it runs in scratch; the record says topic
            note = (f"[{dt.date.today().isoformat()} Claude] Runs in life/{rec['rel']}, a new topic folder (picked "
                    f"by the dispatcher{why}). Change the folder to run it somewhere else.")
            ops.edit(txn, tid, assignee_cwd=rec["folder"], notes=add_note(t["notes"], note))
        elif rec["decision"] == "existing":
            note = (f"[{dt.date.today().isoformat()} Claude] Runs in life/{rec['rel']} (picked by the "
                    f"dispatcher{why}). Change the folder to run it somewhere else.")
            ops.edit(txn, tid, assignee_cwd=rec["folder"], notes=add_note(t["notes"], note))
        else:
            note = (f"[{dt.date.today().isoformat()} Claude] No existing project fits this{why}, so its "
                    f"first run starts a new one with the start-project skill.")
            ops.edit(txn, tid, notes=add_note(t["notes"], note))
    return True


# --- intake: how big is a new task (coordinator.intake, MTD-oex446) ------------------

def intake_mode(cfg: dict) -> str:
    """coord_intake as "split", "size" or "off"; "off" when the coordinator is off. Other values count
    as off."""
    if not cfg.get("coordinator", True):
        return "off"
    v = cfg.get("coord_intake", DEFAULTS["coord_intake"])
    if isinstance(v, bool) or v is None:
        return "size" if v else "off"
    v = str(v).strip().lower()
    return "split" if v == "split" else "size" if v in ("size", "on") else "off"


SPLIT_TAG = "split"
PLAN_TAG = "plan"
BACKLOG_TAG = "backlog"   # backlog.TAG (backlog imports this module): a task that is one Pebble ticket


def has_size_tag(t: dict) -> bool:
    return any(x.startswith(("model:", "effort:")) for x in t["tags"])


def can_split(tasks: dict, t: dict) -> bool:
    """A task may be split only while it has no open subtasks of its own and does not repeat (its
    parts would reopen with it and never run again in the same cycle)."""
    return not t.get("repeat") and not any(c["status"] == "open" and not c["archived"] for c in children(tasks, t["id"]))


def intake_actions(cfg: dict, t: dict, tasks: dict) -> tuple[str, ...]:
    """What the intake call may answer for task t (empty: no call): run always; split when
    coord_intake is "split", or when the task is tagged `split`; plan when coord_plan is on or the task
    is tagged `plan` (Alex opting one task in works even while coord_intake is "off", as long as the
    coordinator is on); both need can_split. In "off" mode a task with neither gets no call. A backlog
    task (one Pebble ticket, already sized to one session by backlog_judge) is not offered split by the
    global mode, only by its own `split` tag (MTD-lzci3z)."""
    if not cfg.get("coordinator", True):
        return ()
    mode = intake_mode(cfg)
    free = can_split(tasks, t)
    extra = []
    if ((mode == "split" and BACKLOG_TAG not in t["tags"]) or SPLIT_TAG in t["tags"]) and free:
        extra.append("split")
    if (cfg.get("coord_plan") or PLAN_TAG in t["tags"]) and free:
        extra.append("plan")
    if mode == "off" and not extra:
        return ()
    return ("run", *extra)


def needs_intake(tasks: dict, runs: dict, routes: dict, intakes: dict, td: dt.date, cfg: dict) -> list[dict]:
    """Tasks to size: assigned to claude, top-level, active, never run, not decided yet, and with
    their routing settled (a folder, a routing record, or routing off)."""
    ran = {r["task"] for r in runs.values() if not r.get("job")}
    return [t for t in tasks.values()
            if t["assignee"] == "claude" and t["parent"] is None and not chat.is_chat(t)
            and t["id"] not in intakes and t["id"] not in ran
            and (t["assignee_cwd"] or t["id"] in routes or not cfg.get("route", True))
            and is_active(tasks, t["id"], td)]


def intake_skip(t: dict, routes: dict) -> str | None:
    """Why a task is not sized (no call), or None."""
    if has_size_tag(t):
        return "Alex chose a model or effort"
    if (t.get("capture") or {}).get("source") == "watch":
        return "watch capture"
    if (routes.get(t["id"]) or {}).get("decision") == "new":
        return "new project (its first run sizes itself)"
    return None


def intake_new(store: Store, cfg: dict, td: dt.date, dry_run: bool = False) -> None:
    """Size the tasks that need it (coordinator.intake, one call each, several at once), record each
    decision in state["intake"] and apply it. Outside the state lock, like route_new. A failed or slow
    call is run/normal: the task runs as before."""
    if not cfg.get("coordinator", True):
        return
    with state_lock(store) as box:
        st = box["state"]
        runs, routes, intakes = st["runs"], st.get("routes") or {}, st.get("intake") or {}
        box["state"] = None   # read only
    if runner.quota_block(runs):
        return
    tasks = store.read()
    todo = needs_intake(tasks, runs, routes, intakes, td, cfg)
    if intake_mode(cfg) == "off":   # only tasks tagged split or plan get a call
        todo = [t for t in todo if intake_actions(cfg, t, tasks)]
    if not todo:
        return
    now = dt.datetime.now().astimezone().isoformat(timespec="seconds")
    skipped = {t["id"]: intake_skip(t, routes) for t in todo}
    call = [t for t in todo if not skipped[t["id"]]]
    if dry_run:
        for t in call:
            log(f"would size {t['id']} {t['title']!r}")
        return
    ctx = {"tasks": tasks, "runs": runs}
    decided = []
    if call:
        from concurrent.futures import ThreadPoolExecutor
        def one(t):
            att = [a["target"] for a in store.artifacts(task=t["id"]) if a.get("attached")]
            return coordinator.intake(t, {**ctx, "route": routes.get(t["id"]), "attachments": att}, cfg,
                                      intake_actions(cfg, t, tasks))
        with ThreadPoolExecutor(min(ROUTE_WORKERS, len(call))) as ex:
            decided = list(zip(call, ex.map(one, call)))
    with state_lock(store) as box:
        st = box["state"]
        intakes = st.setdefault("intake", {})
        for t in todo:
            if skipped[t["id"]] and t["id"] not in intakes:
                intakes[t["id"]] = {"at": now, "skipped": skipped[t["id"]]}
                log(f"intake {t['id']} {t['title']!r}: skipped ({skipped[t['id']]})")
        for t, rec in decided:
            if t["id"] in intakes:
                continue   # another poll got there first
            rec["applied"] = apply_intake(store, t["id"], rec, st["runs"], cfg)
            intakes[t["id"]] = rec
            what = (f"split into {len(rec['subtasks'])} parts" if rec["action"] == "split"
                    else "plan first on Fable" if rec["action"] == "plan" else f"{rec['action']} {rec['size']}")
            msg = f"intake {t['id']} {t['title']!r}: {what}"
            if rec.get("reason"):
                msg += f" ({rec['reason']})"
            if rec.get("error"):
                msg += f" ERROR {rec['error']}"
            if (rec["size"] in ("trivial", "routine") or rec["action"] in ("split", "plan")) and not rec["applied"]:
                msg += " (not applied: the task changed meanwhile)"
            log(msg)


def intake_unchanged(t: dict | None, tid: str, runs: dict) -> bool:
    """The guard for applying an intake decision: the task is still Claude's, top-level, never run,
    and Alex has not chosen a model or effort meanwhile."""
    return not (t is None or t["assignee"] != "claude" or t["parent"] or has_size_tag(t)
                or any(r["task"] == tid for r in runs.values() if not r.get("job")))


def apply_intake(store: Store, tid: str, rec: dict, runs: dict, cfg: dict | None = None) -> bool:
    """Put a sizing decision on the task unless it changed while claude was deciding (no longer
    Claude's, no longer top-level, run, or given a model:/effort: tag). trivial: tags model:sonnet and
    effort:low plus a dated note; routine: model:sonnet and a note (task_model=auto, todo 6fn9); hard:
    nothing to write (the default, Opus); split: apply_split. rec["tags"]: the tags it put on."""
    if rec.get("action") == "split":
        return apply_split(store, tid, rec, runs, cfg or config())
    if rec.get("action") == "plan":
        return apply_plan(store, tid, rec, runs, cfg or config())
    tags = list(taskmodel.size_tags(rec.get("size"), cfg or config())) if rec.get("action") == "run" else []
    if not tags:
        return True
    with store.transaction("claude") as txn:
        t = txn.tasks.get(tid)
        if not intake_unchanged(t, tid, runs):
            return False
        why = f" ({rec['reason']})" if rec.get("reason") else ""
        what = ("Sized as small: runs on sonnet at low effort" if rec["size"] == "trivial" else
                "Sized as routine: runs on sonnet")
        note = (f"[{dt.date.today().isoformat()} Claude] {what}{why}. "
                f"Remove the model:/effort: tags to run it on the default.")
        ops.edit(txn, tid, tags=[*t["tags"], *tags], notes=add_note(t["notes"], note))
    rec["tags"] = tags
    return True


def part_tags(size: str, cfg: dict | None = None) -> list[str]:
    """A split part's or a follow-up's size tags (taskmodel.size_tags; an old "normal" is hard: none)."""
    return list(taskmodel.size_tags(size, cfg or config()))


def apply_split(store: Store, tid: str, rec: dict, runs: dict, cfg: dict) -> bool:
    """Split the task (MTD-jc4sr2): its parts become subtasks assigned to Claude, in one transaction,
    with their size tags and notes, and a dated note on the task. Not applied when the task changed
    meanwhile (intake_unchanged), or may no longer be split (intake_actions: the tag or the mode
    gone, open subtasks of its own, a repeat). Records the part ids in run order as rec["children"]
    (what split_holds schedules by) and rec["kind"] = "split". A task with no folder gets its scratch
    folder now, so task_cwd runs every part there too."""
    parts = rec.get("subtasks") or []
    if not parts:
        return False
    with store.transaction("claude") as txn:
        t = txn.tasks.get(tid)
        if not intake_unchanged(t, tid, runs) or "split" not in intake_actions(cfg, t, txn.tasks):
            return False
        kids = [ops.add(txn, p["title"], parent=tid, assignee="claude", tags=part_tags(p["size"], cfg),
                        notes=p.get("notes") or "")["id"] for p in parts]
        why = f" ({rec['reason']})" if rec.get("reason") else ""
        how = "side by side" if split_parallel(txn.tasks, rec, txn.tasks[kids[0]]) else "one after another"
        note = (f"[{dt.date.today().isoformat()} Claude] Split into {len(kids)} parts that run {how}, "
                f"then this task runs last to check the whole{why}. To run it as one job instead, archive the parts.")
        ops.edit(txn, tid, notes=add_note(t["notes"], note))
        scratch = not t["assignee_cwd"]
    if scratch:
        (work_root() / tid).mkdir(parents=True, exist_ok=True)
    rec.update(kind="split", children=kids)
    return True


PLAN_NOTES = """\
Write the plan for the parent task (id {parent}): the decisions, the steps in order, the files to touch, and
what done looks like. Put it in your final message and, in a Pebble project, as tickets or docs the way that
project's CLAUDE.md says. Do none of the work itself: the parent task runs after this and carries the plan out."""


def apply_plan(store: Store, tid: str, rec: dict, runs: dict, cfg: dict) -> bool:
    """Plan first (MTD-qlekld): a split with one part. Adds the subtask "Plan: <title>" (Claude, tags
    model:fable effort:high) and a dated note on the task; records it as the only child with
    rec["kind"] = "plan", so split_holds makes the task wait for it. Same guards as apply_split."""
    with store.transaction("claude") as txn:
        t = txn.tasks.get(tid)
        if not intake_unchanged(t, tid, runs) or "plan" not in intake_actions(cfg, t, txn.tasks):
            return False
        kid = ops.add(txn, f"Plan: {t['title']}", parent=tid, assignee="claude",
                      tags=["model:fable", "effort:high"], notes=PLAN_NOTES.format(parent=tid))["id"]
        why = f" ({rec['reason']})" if rec.get("reason") else ""
        note = (f"[{dt.date.today().isoformat()} Claude] Planning first on Fable{why}; this task runs after the "
                f"plan. Archive the Plan subtask to skip it.")
        ops.edit(txn, tid, notes=add_note(t["notes"], note))
        scratch = not t["assignee_cwd"]
    if scratch:
        (work_root() / tid).mkdir(parents=True, exist_ok=True)
    rec.update(kind="plan", children=[kid])
    return True


# --- follow-through: an answered Ask Alex ticket restarts the blocked work (MTD-zp8btv) ------

FOLLOWUP_CAP = 3        # coordinator calls per poll
FOLLOWUP_MAX_DAYS = 7   # older answers are recorded as skipped: switching it on never replays old ones
# A job or the backlog worker that should pick an answer up gets this long first. Not forever: on
# 2026-11-19 the backlog judge held every answered Ask Alex ("they need Alex") and answers sat 3-8 days.
FOLLOWUP_GRACE_H = 2


def followup_on(cfg: dict) -> bool:
    """coord_followup: true/false by hand, "on"/"off" from Settings or `todo settings`; off when the
    coordinator is off. An unknown string counts as off."""
    if not cfg.get("coordinator", True):
        return False
    v = cfg.get("coord_followup", DEFAULTS["coord_followup"])
    if isinstance(v, str):
        return v.strip().lower() in ("on", "true", "yes", "1")
    return bool(v)


def followup_projects() -> list[str]:
    """The projects in the Pebble index (the app's cached scan plus folders added by hand), hidden ones
    left out. No pb call: the dispatcher has no Pebble instance of its own."""
    from . import pebble
    return [p for p, hidden in pebble.Pebble(route.config_dir(), state_dir()).paths() if not hidden]


def followup_owner(store: Store, path: str, a: dict, runs: dict, cfg: dict, modes: dict) -> str | None:
    """Who should pick this answer up (then followup_new waits FOLLOWUP_GRACE_H first): a managed job of the project
    (jobtrig, Jobs 3b), or the backlog worker (an answered Ask Alex is ready work in a project it
    works; ZZ test tickets only where the backlog was set on by hand). `modes` caches backlog's
    chosen/owned lookups for the poll."""
    from . import backlog, jobtrig
    root = Path(path).resolve()
    job = jobtrig.answer_owner(store, root, a, runs)
    if job:
        return f"job {job} should pick it up"
    if backlog.config(cfg)["backlog"] != "on":
        return None
    if "chosen" not in modes:
        modes["chosen"], modes["owned"] = backlog.overrides(), backlog.job_projects(store)
    on, _ = backlog.project_mode({"path": path}, modes["chosen"], modes["owned"],
                                 dt.datetime.now(dt.timezone.utc))
    if on and (not backlog.ZZ_RE.match(a["title"]) or modes["chosen"].get(path) == "on"):
        return "the backlog worker should start it"
    return None


def followup_blocks(path: str, tid: str) -> list[str]:
    """"<id> <title>" of the live tickets that wait on `tid`, from the app's ticket index."""
    from . import pebble
    try:
        tickets = pebble.cached_tickets(path) or []
    except Exception:   # noqa: BLE001  (context only)
        return []
    return [f"{t['id']} {t['title']}" for t in tickets if tid in (t.get("blocked_by") or [])]


def followup_new(store: Store, cfg: dict, dry_run: bool = False, only: set[str] | None = None) -> list[dict]:
    """For each Ask Alex ticket Alex answered that no session picked up (pebble.answered, every
    project in the index), once per "<project>:<ticket>": one coordinator call (at most FOLLOWUP_CAP
    a poll) that may add a top-level Claude task in the project (apply_followup). An answer a managed
    job or the backlog worker should pick up waits FOLLOWUP_GRACE_H hours (no record; still answered
    after that, the call is made and told who was expected to). Answers older than FOLLOWUP_MAX_DAYS
    get no call and a record with "skipped". A failed call adds nothing and is not retried; the ticket stays in the
    app's "answered, not picked up" list. Records live in state["followups"]. Outside the state lock,
    like intake_new. `only`: these keys and no others (a live try). Returns the new records."""
    if not followup_on(cfg):
        return []
    from . import pebble
    with state_lock(store) as box:
        st = box["state"]
        runs, done, sigs = st["runs"], st.get("followups") or {}, st.get("followup_sigs") or {}
        box["state"] = None   # read only
    if runner.quota_block(runs):
        return []
    now = dt.datetime.now().astimezone()
    skips: dict[str, dict] = {}
    call: list[tuple[str, dict]] = []
    seen_sigs: dict[str, list] = {}
    modes: dict = {}
    for path in followup_projects():
        sig = pebble.signature(path)
        if sig is None or (only is None and sigs.get(path) == sig):
            continue   # nothing written to this project's .pebble since every answer in it was handled
        settled = True
        for a in pebble.answered(path):
            key = f"{path}:{a['id']}"
            if key in done or (only is not None and key not in only):
                continue
            a = {**a, "project": path, "key": key}
            if now - a["time"] > dt.timedelta(days=FOLLOWUP_MAX_DAYS):
                why = f"answered {a['time'].date().isoformat()}, over {FOLLOWUP_MAX_DAYS} days ago"
            else:
                why, owner = None, followup_owner(store, path, a, runs, cfg, modes)
                if owner and now - a["time"] < dt.timedelta(hours=FOLLOWUP_GRACE_H):
                    settled = False   # theirs for now: look again next poll
                    continue
                if owner:
                    a["owner"] = owner
            if why:
                skips[key] = {"at": now.isoformat(timespec="seconds"), "project": path, "ticket": a["id"],
                              "skipped": why}
            elif len(call) < FOLLOWUP_CAP:
                call.append((key, a))
            else:
                settled = False   # over the cap: next poll
        if settled:
            seen_sigs[path] = sig
    if dry_run:
        for key, a in call:
            log(f"would follow up {key} {a['title']!r}")
        return []
    if not skips and not call and not seen_sigs:
        return []
    tasks = store.read()
    decided = []
    if call:
        from concurrent.futures import ThreadPoolExecutor

        def one(item):
            key, a = item
            return coordinator.followup(a, {"tasks": tasks, "runs": runs,
                                            "blocks": followup_blocks(a["project"], a["id"])}, cfg)
        with ThreadPoolExecutor(len(call)) as ex:
            decided = list(zip(call, ex.map(one, call)))
    out = []
    with state_lock(store) as box:
        st = box["state"]
        recs = st.setdefault("followups", {})
        intakes = st.setdefault("intake", {})
        for key, rec in skips.items():
            if key not in recs:
                recs[key] = rec
                out.append(rec)
                log(f"follow-up {key}: skipped ({rec['skipped']})")
        for (key, a), rec in decided:
            if key in recs:
                continue   # another poll got there first
            rec.update(project=a["project"], ticket=a["id"], answered=a["time"].isoformat(timespec="seconds"))
            if rec["action"] == "task":
                rec["task"] = apply_followup(store, a, rec, intakes)
            recs[key] = rec
            out.append(rec)
            msg = f"follow-up {key} {a['title']!r}: {rec['action']}"
            if rec.get("task"):
                msg += f" -> task {rec['task']} {rec['title']!r} ({rec['size']})"
            if rec.get("reason"):
                msg += f" ({rec['reason']})"
            if rec.get("error"):
                msg += f" ERROR {rec['error']}"
            log(msg)
        if only is None:
            st.setdefault("followup_sigs", {}).update(seen_sigs)
    return out


def apply_followup(store: Store, a: dict, rec: dict, intakes: dict) -> str:
    """Add the follow-up as a top-level Claude task in the ticket's project, sized by the call (its
    intake record is filled in, so it is not sized again). Never touches the Pebble ticket: the run
    closes or updates it as its project's CLAUDE.md says. Returns the new task's id."""
    from . import backlog
    title = rec["title"]
    if backlog.ZZ_RE.match(a["title"]) and not backlog.ZZ_RE.match(title):
        title = rec["title"] = f"ZZ test {title}"   # a test ticket's follow-up is a test task too
    notes = "\n\n".join(x for x in (
        rec.get("notes"), f"Alex's answer: {a['answer']}",
        f"From Ask Alex ticket {a['id']} (answered {a['time'].date().isoformat()}).") if x)
    with store.transaction("claude") as txn:
        t = ops.add(txn, title, assignee="claude", assignee_cwd=a["project"], tags=part_tags(rec["size"]),
                    notes=notes)
    intakes[t["id"]] = {"at": rec["at"], "model": rec.get("model"), "action": "run", "size": rec["size"],
                        "reason": f"follow-up of {a['id']}: {rec.get('reason') or ''}".rstrip(": "),
                        "cost": None, "error": None, "applied": True, "followup": a["key"]}
    return t["id"]


def run_route(t: dict, prev: dict | None, fresh: bool, routes: dict) -> dict | None:
    """What a run record says about routing, for its prompt: {"decision": "new", ...} on the
    task's first cycle while it still has no folder (and on retries of that cycle), {"decision":
    "existing", ...} while it runs in the folder routing gave it; else None."""
    rec = routes.get(t["id"])
    if not rec:
        return None
    keep = {k: rec[k] for k in ("decision", "rel", "reason") if rec.get(k)}
    if rec["decision"] == "new" and not t["assignee_cwd"] and (
            prev is None or (not fresh and (prev.get("route") or {}).get("decision") == "new")):
        return keep
    if rec["decision"] == "existing" and t["assignee_cwd"] == rec.get("folder"):
        return keep
    return None


def assign_seq(store: Store, tasks: dict) -> None:
    """Tag each task with `_seq`: how many times it has been assigned to claude (from the event
    log). A hand-back records the seq it saw, so a later re-assignment is a new cycle."""
    counts: dict[str, int] = {}
    for ev in store.events():
        for tid, fields in ev.get("changes", {}).items():
            if "assignee" in fields and fields["assignee"][1] == "claude":
                counts[tid] = counts.get(tid, 0) + 1
        snap = ev.get("snapshot")
        if ev["op"] == "add" and snap and snap.get("assignee") == "claude":
            counts[ev["task"]] = counts.get(ev["task"], 0) + 1
    for tid, t in tasks.items():
        t["_seq"] = counts.get(tid, 0)


# --- the run -----------------------------------------------------------------

PROMPT = """\
You are working on a task from Alex's to-do list that was assigned to Claude.

## The task

Id: {id}
Title: {path}
{fields}
{notes}{subtasks}
{attached}## How to work

- Do the task. Your working directory is {cwd}.
- You can read and change Alex's to-do list with {todo} (see `{todo} --help`).
- Subtasks are your progress bar: Alex watches them tick in his app. Before the real work,
  break the job into 2 to 7 concrete steps under this task, one command each:
  `{todo} add "<step>" --parent {id} --estimate <minutes of work, e.g. 1m>` (it prints the new
  subtask's id; the estimate is your honest guess, skill estimating-task-time). If the task already
  has subtasks (listed above), work through those and add only what is missing. Tick each
  one the moment it is finished: `{todo} done <subtask id>`. Leave steps you did not do open.
- When the task names a person ("Jordan"), work out who it is before acting, from what Alex already has:
  life/relationships/<name>/, Google Photos people (search the name; google-photos-download skill, via
  the logged-in automation Chrome, never stop it), contacts, past tasks. Use the real photo or facts,
  never invent a generic stand-in. Needs-alex only if genuinely ambiguous.
- Notes worth keeping on the task: `{todo} edit {id} --add-note "..."`.
- Do not complete or archive this task itself: the dispatcher does that from your status line.
- If you need something only Alex can give (see the MVP rule below: a login, money, something
  physical), stop and say what you need. He can reply, and you will continue this same conversation.
- Never park a task on "once Alex plugs in / connects / adds a card / turns it on". First look
  for a route that doesn't need it (another site, a free tool, a written form, a different
  skill) and use it. If you still must wait on a thing Alex has to set up, or on a date or an
  outside reply, queue your own re-check before you finish: a subtask assigned to Claude that
  starts by itself: `{todo} add "Re-check: <what>, then <next step>" --parent {id}`, then
  `{todo} edit <new id> --hide-until <date> --assign claude --cwd {cwd}` (hide before or with
  assigning, or it starts at once; it runs when the date arrives; for a set time of day, assign
  it from a one-shot systemd user timer instead). If the wait is for the watch or the phone to be
  on adb (wireless debugging), do NOT use a date: add the re-check with `--tag needs-watch` (or
  `needs-phone`, or both): `{todo} add "Re-check: <what>, then <next step>" --parent {id} --tag needs-watch`,
  then `{todo} edit <new id> --assign claude --cwd {cwd}`. It starts by itself within about 2 minutes
  of the device being on adb, and that session must hold the shared adb lock around installs
  (`flock ~/.local/state/wear-adb/lock <cmd>`). Project work in a Wear repo can instead use a
  blocked Pebble ticket `Watch: watch on adb - <what>` (the shared watch-adb-deploy job picks it up). Say in
  your final message what will happen on its own and when. Promise nothing ("I'll do X
  Monday") that isn't queued like that.
- Hard planning goes to Fable: when the job needs real design (a new system or architecture, a
  big job broken into many steps or tickets), hand that part to one subagent with model "fable"
  and the brief, the files to read and what to return; check its plan, then carry it out
  yourself on cheaper models. Use Fable for nothing else.
{decide}{queue}{lean}{retry}{route}{watch}
## How to finish

Your final message is saved on the task and its first line goes to Alex's phone. So:
first line: one sentence, under 120 characters, saying what you did or what you need.
Then any detail worth keeping.
{shape}{artifacts}Last line, exactly one of:
STATUS: done
STATUS: needs-alex
"""


ROUTED_EXISTING = """\
- The dispatcher chose this folder for the task (life/{rel}{why}): it is that project's
  folder, so its CLAUDE.md and rules apply. If the task plainly belongs somewhere else, say so
  in your final message.
"""

ROUTED_NEW = """
## This task starts a new project

Before this run the dispatcher looked for the project this task belongs to and found none{why}:
it reads as new work for several sessions. This run does the whole job: it sets the project
up, plans it, and then delivers what the task asks.

1. Set it up: follow the start-project skill (~/.claude/skills/start-project/SKILL.md), steps
   1 to 5: choose the location, bootstrap, write CLAUDE.md, file the root `Plan:` ticket,
   commit. The brief is this task's title and notes above, verbatim. Skip its step 6 (the
   hand-off): this is a headless run under todo-dispatch, so handoff.sh and handoff_model.sh
   must not run here.
2. Record the folder on this task: `{todo} edit {id} --cwd "<absolute project folder>"`.
   Later runs of this task start there.
3. Plan it now, on Fable: hand the root ticket's job (`pb show <ID>`) to one subagent with
   model "fable" and effort "high", working in the project folder: the `## Plan` section and
   rules in CLAUDE.md, the tickets, then close the root ticket with its summary comment. Tell
   it to skip the ticket's last step (the hand-off): you are the loop. Read what it wrote,
   fix anything plainly wrong, and commit.
4. Work the tickets, in this same run, until the task is delivered: `pb ready`, one ticket at
   a time (a subagent per ticket keeps your context small), committing as you go. Use this
   task's subtasks as the progress bar for the big steps.
5. Deliver an MVP: make the design and product calls yourself with the recommended default and
   write them down. Stop only for what Alex alone can give: a login, money, something physical,
   anything binding or irreversible (file it as an `Ask Alex:` ticket too). Finish needs-alex
   only then, saying exactly what you need; otherwise finish done, saying where the project is
   and what it delivered.

Never ask Alex to run, paste or launch anything (no `cd ... && claude ...` lines, no "run
this on Fable"): whatever a command would do, do it yourself in this run.

If an earlier attempt already made the project (check this task's notes and folder, and life/),
carry on from where it got to rather than making a second one.
"""


CONTINUE_PROMPT = """\
This session was cut off before it finished (a reboot, a kill or the plan's usage limit). Task
"{title}" (id {id}) is still yours. Check its subtasks (`{todo} show {id}`) and the files you
were working on to see what is already done, then carry on from there; do not redo finished
work. Finish exactly as the original instructions say: first line one sentence under 120
characters saying what you did or what you need, then any detail, and the last line exactly the
STATUS line the original instructions asked for (`STATUS: done` or `STATUS: needs-alex`).
"""


REPLY_PROMPT = """\
Alex replied to you about this task ("{title}", id {id}) in his to-do app:

{text}

Carry on from where you left off. Keep the subtasks of task {id} as your progress bar
(`{todo} add "<step>" --parent {id}`, `{todo} done <subtask id>`); do not complete or archive
task {id} itself. Finish the same way as before: first line one sentence under 120 characters
saying what you did or what you need, then any detail, and the last line exactly one of:
STATUS: done
STATUS: needs-alex
"""


REVIEW_PROMPT = """\
An automatic reviewer read your final message and what was recorded while you worked on this task
("{title}", id {id}), and sent it back:

{message}

Finish what it says is missing. If the reviewer is wrong (it cannot see files, only your messages
and a summary of your tool calls), do not redo work: say so, with the evidence (paths, commands,
what they showed). Keep the subtasks of task {id} as your progress bar; do not complete or archive
task {id} itself. Finish the same way as before: first line one sentence under 120 characters
saying what you did or what you need, then any detail, and the last line exactly one of:
STATUS: done
STATUS: needs-alex
"""


FOLLOWUP_PROMPT = """\
You finished this task ("{title}", id {id}) earlier in this session. Alex has a follow-up for you
in his to-do app: a question about what you did, or something more to do.

{text}

Answer it or do it here, in this same session. For new work, keep the subtasks of task {id} as your
progress bar (`{todo} add "<step>" --parent {id}`, `{todo} done <subtask id>`); do not complete,
reopen or archive task {id} itself. Finish the same way as before: first line one sentence under
120 characters saying what you did, answered or need, then any detail, and the last line exactly one of:
STATUS: done
STATUS: needs-alex
"""


WATCH = """
## This was dictated on Alex's watch

The title is the words he said, recognised by his watch: short, and it may be misheard. Read them
for what he meant. If they are Alex's own to-do (a chore, an errand, a reminder) and not a job
for you, do not do it: give the task a clear title, set the due date, repeat or list the words ask
for (`{todo} edit {id} --title "..." --due ... --repeat ... --list ...`), and end with the last
line `STATUS: yours`. The task stays on his list as his own. If you cannot tell what he meant,
do not guess: leave the words alone and end with `STATUS: yours`. The words he said are kept
separately, so retitling loses nothing.
"""


def route_text(routed: dict | None, tid: str) -> str:
    """The prompt's part about routing (run_route's record on the run), or ""."""
    if not routed:
        return ""
    why = f": {routed['reason']}" if routed.get("reason") else ""
    if routed["decision"] == "existing":
        return ROUTED_EXISTING.format(rel=routed.get("rel", "?"), why=why)
    if routed["decision"] == "new":
        return ROUTED_NEW.format(why=f" ({routed['reason']})" if routed.get("reason") else "", todo=TODO, id=tid)
    return ""


SPLIT_PARENT = """
The subtasks with a Result are the parts this task was split into: each ran as its own session, and
the result it reported is under it. Do not redo them. Check that together they did what this task asks, do
only what is left, and report the whole briefly.
"""

PLAN_PARENT = """
A Fable session already planned this (result above and in the Plan subtask): carry the plan out; do not start another Fable subagent for planning.
"""

PART_RESULT_MAX = 1200   # of each done part's result in its parent's prompt


def render_prompt(tasks: dict, tid: str, cwd: Path, attempts: int, again: bool = False,
                  routed: dict | None = None, attached: str = "", intakes: dict | None = None) -> str:
    """`attached`: attachments.prompt_lines of the task, or ''. `intakes`: the dispatch state's intake
    records, for a split parent (its parts' results) or part (which part it is)."""
    t = tasks[tid]
    intakes = intakes or {}
    fields = []
    if t["parent"] and t["parent"] in tasks:
        fields.append(f"Parent task: {t['parent']} (`{TODO} show {t['parent']}` has its notes and earlier results)")
        part = part_of(intakes, tid)
        if part and part[0] == t["parent"] and (intakes.get(part[0]) or {}).get("kind") == "plan":
            fields.append("This subtask is the planning step for its parent task, which runs after it and carries "
                          "the plan out. Write the plan; do none of the work.")
        elif part and part[0] == t["parent"] and split_parallel(tasks, intakes.get(part[0]), t):
            k, n = part[1].index(tid) + 1, len(part[1])
            fields.append(f"Part {k} of {n}: the parent task was split into independent parts that run side by side, "
                          f"each as its own session (others may be running now, in their own working copies), and "
                          f"it runs last to check the whole. Do only this part.")
        elif part and part[0] == t["parent"]:
            k, n = part[1].index(tid) + 1, len(part[1])
            earlier = [tasks[x] for x in part[1][:k - 1] if x in tasks and not tasks[x]["archived"]]
            fields.append(f"Part {k} of {n}: the parent task was split into parts that run one after another, each as "
                          f"its own session, and it runs last to check the whole. Do only this part."
                          + (" Earlier parts' results are on the parent's subtasks: "
                             + ", ".join(f"`{TODO} show {e['id']}` ({e['title'][:60]})" for e in earlier) + "."
                             if earlier else ""))
    if t["due"]:
        fields.append(f"Due: {t['due']}")
    if t["repeat"]:
        fields.append(f"Repeats: every {t['repeat']['every']} (from {t['repeat']['from']})")
    if t["completed"]:
        fields.append(f"Last done: {t['completed']}")
    if t["tags"]:
        fields.append(f"Tags: {', '.join(t['tags'])}")
    if t["list"]:
        fields.append(f"List: {t['list']}")
    notes = f"\nNotes:\n{t['notes'].rstrip()}\n" if t["notes"].strip() else ""

    order = {c: i for i, c in enumerate((intakes.get(tid) or {}).get("children") or [])}   # a split's parts
    ran = [c for c in order if c in tasks and tasks[c]["status"] == "done" and not tasks[c]["archived"]]

    def walk(pid, depth):
        lines = []
        for c in sorted(children(tasks, pid), key=lambda c: (c["created"] or "", order.get(c["id"], len(order)))):
            if c["archived"]:
                continue
            box = "x" if c["status"] == "done" else " "
            lines.append(f"{'  ' * depth}- [{box}] {c['title']} (id {c['id']})")
            if c["id"] in ran:   # its notes hold its brief and this same result
                res = (c.get("assignee_result") or "").strip() or "(no result recorded)"
                res = res if len(res) <= PART_RESULT_MAX else res[:PART_RESULT_MAX].rstrip() + " [...]"
                lines += [f"{'  ' * depth}    Result: {ln}" if i == 0 else f"{'  ' * depth}    {ln}"
                          for i, ln in enumerate(res.splitlines())]
            elif c["notes"].strip():
                lines += [f"{'  ' * depth}    {ln}" for ln in c["notes"].strip().splitlines()]
            lines += walk(c["id"], depth + 1)
        return lines

    subs = walk(tid, 0)
    subtasks = ("\nSubtasks:\n" + "\n".join(subs) + "\n" + ((PLAN_PARENT if (intakes.get(tid) or {}).get("kind") == "plan" else SPLIT_PARENT) if ran else "")) if subs else ""
    retry = ""
    if attempts > 1 or again:
        retry = (f"- This is attempt {attempts}: an earlier run was interrupted or failed. Check what it "
                 f"already did (files in the working directory, the task's notes) before redoing work.\n")
    watch = WATCH.format(todo=TODO, id=tid) if (t.get("capture") or {}).get("source") == "watch" else ""
    path = " > ".join(x for x in (path_title(tasks, tid), t["title"]) if x)
    return PROMPT.format(id=tid, path=path, fields="\n".join(fields),
                         notes=notes, subtasks=subtasks, attached=attached, cwd=cwd, todo=TODO, retry=retry, route=route_text(routed, tid), watch=watch, lean=runner.LEAN + topics.memory_lines(cwd),
                         decide=runner.DECIDE, queue=runner.QUEUE.format(todo=TODO),
                         shape=brief.SHAPE, artifacts=runner.artifacts.PROMPT)


OPUS_NOTE = ("This run continues on Opus ({why}): the earlier turn of this session was on a cheaper model "
             "and stopped. Carry on from what it found.")


def run_model(task: dict, r: dict, cfg: dict) -> str | None:
    """The model run r starts on: its model_pick (todo 6fn9, taskmodel.pick at launch), else the task's tag
    or the setting (a run recorded before model_pick existed)."""
    p = r.get("model_pick")
    return p.get("model") if p else model_for(task, cfg)


def model_for(task: dict, cfg: dict) -> str | None:
    for tag in task["tags"]:
        if tag.startswith("model:") and tag[6:] in MODELS:
            return tag[6:]
    return cfg["model"]


def effort_for(task: dict, cfg: dict) -> str | None:
    for tag in task["tags"]:
        if tag.startswith("effort:") and tag[7:] in EFFORTS:
            return tag[7:]
    return cfg.get("effort")


def review_mode(cfg: dict) -> str:
    """coord_review as "on", "shadow" or "off" (true/false accepted); "off" when coordinator is off."""
    if not cfg.get("coordinator", True):
        return "off"
    v = cfg.get("coord_review", "on")
    if isinstance(v, bool) or v is None:
        return "on" if v else "off"
    v = str(v).strip().lower()
    return v if v in ("on", "shadow", "off") else "shadow"   # a value it does not know: record, never apply


def would_complete(t: dict | None, r: dict) -> bool:
    """Whether finish_done would complete task t for run r (not a follow-up on a finished task)."""
    return bool(t) and t["status"] == "open" and t["completed"] == r.get("completed_at_dispatch") and not t["archived"]


REVIEW_SAID = {"accept": "accepted", "send_back": "sent back", "follow_up": "accepted with a follow-up",
               "alex": "needs Alex"}
FOLLOW_UP_TAG = "review-followup"   # a subtask the reviewer filed (Tasks.follow_up); it gets no follow-up of its own


def review_step_summary(rec: dict) -> str:
    said = REVIEW_SAID[rec["verdict"]]
    what = (rec["message"] if rec["verdict"] == "send_back" else
            f"{rec['reason']} Still to do: {rec['message']}".strip() if rec["verdict"] == "follow_up" else rec["reason"])
    if rec.get("error"):
        what = f"(the review failed: {rec['error']})"
    return (f"Review{' of the hand-back' if rec.get('handback') else ''}{' (shadow)' if rec['shadow'] else ''}: "
            f"{said}. {what}").strip()


class Tasks(runner.Owner):
    """The runner's owner for dispatch: a run is one cycle of a to-do task assigned to Claude."""

    def prepare(self, store: Store, r: dict, cfg: dict) -> tuple[str, str | None]:
        tasks = store.read()
        tid = r["task"]
        if tid not in tasks:
            raise Gone("task vanished")
        if r.get("resumed_from"):   # runner.run resumes that session with this
            text = CONTINUE_PROMPT.format(title=tasks[tid]["title"], id=tid, todo=TODO)
            if "after_readonly" in r:   # the read-only lane's run asked for the folder (readonly.py)
                text = readonly.NEEDS_WRITE_NOTE.format(what=r["after_readonly"] or "see above") + "\n\n" + text
            elif r.get("readonly"):
                text += readonly.prompt_text(r)
            if (r.get("model_pick") or {}).get("by") == "escalated":
                text = OPUS_NOTE.format(why=r["model_pick"]["why"]) + "\n\n" + text
            return text, run_model(tasks[tid], r, cfg)
        if chat.is_chat(tasks[tid]):
            about = tasks[tid]["chat"].get("about")
            return (chat.render_prompt(tasks, tid, Path(r["cwd"]), chat.file_lines(store, tasks[tid]["chat"].get("files")),
                                       fork=bool(r.get("fork_from")),
                                       session=bool(about and runner.latest_run(store.runs(task=about), about)),
                                       model_note=taskmodel.CHAT_NOTE.format(todo=TODO, chat=tid)
                                       if (r.get("model_pick") or {}).get("by") == "chat" else ""),
                    run_model(tasks[tid], r, cfg))
        text = render_prompt(tasks, tid, Path(r["cwd"]), r["attempts"], r.get("again", False),
                             r.get("route"), attachments.prompt_lines(store, tasks, tid),
                             store.dispatch_meta("intake", {}) or {})
        if r.get("share"):   # an extra job in a busy project: its own working copy (share.py)
            text += share.prompt_text(Path(r["root"]), Path(r["share"]))
        if r.get("readonly"):   # beside the job holding the folder, read-only (readonly.py)
            text += readonly.prompt_text(r)
        if r.get("readonly_found"):   # a read-only run's findings, when its session could not be resumed
            text += ("\n\n## What a read-only run of this task already found\n\nIt ran beside another job and "
                     f"stopped because it has to change files ({r.get('after_readonly') or '?'}). Carry on from "
                     f"here, with normal permissions:\n\n{r['readonly_found']}\n")
        if (r.get("model_pick") or {}).get("by") == "escalated":
            text += f"\n\n## This run is on Opus\n\n{r['model_pick']['why'].capitalize()}: an earlier run of this task on a cheaper model did not finish it. Check what it already did before redoing work.\n"
        text += taskmodel.run_note(r.get("model_pick") or {})
        return text, run_model(tasks[tid], r, cfg)

    def reply_model(self, store: Store, r: dict) -> str | None:
        """A reply turn's model: the task's model: tag when it has one now (Alex picked one in the app, or
        a chat tagged itself model:opus, todo 6fn9), else what the run started on."""
        t = store.read().get(r["task"])
        return (taskmodel.tag_model(t) if t else None) or r.get("model")

    def effort(self, store: Store, r: dict, cfg: dict) -> str | None:
        task = store.read().get(r["task"])
        return effort_for(task, cfg) if task else cfg.get("effort")

    def reply_prompt(self, store: Store, r: dict, rep: dict) -> tuple[str, str]:
        tasks = store.read()
        tid = r["task"]
        title = tasks[tid]["title"] if tid in tasks else r["title"]
        if chat.is_chat(tasks.get(tid)):
            # Alex's words, verbatim (the session already knows it is a chat), and the files he sent with them
            return runner.reply_text(rep) + chat.file_lines(store, rep.get("files")), title
        since = (r.get("starts") or [""])[0]
        sent = set(rep.get("files") or [])   # attached in the reply box with this message (todo qtam)
        new = [a["target"] for a in attachments.for_task(store, tasks, tid)
               if a["time"] >= since and a["id"] not in sent] if tid in tasks else []
        text = runner.reply_text(rep) + chat.file_lines(store, rep.get("files")) + ("\n\n(Files Alex attached to the task since you started: "
                                                                          + ", ".join(new) + ")" if new else "")
        # After a finished run it is a follow-up, not the rest of the same job (todo epgv).
        prompt = FOLLOWUP_PROMPT if r.get("status_before_reply") == "done" else REPLY_PROMPT
        return prompt.format(title=title, id=tid, text=text, todo=TODO), title

    def is_chat(self, store: Store, r: dict) -> bool:
        return chat.is_chat(store.read().get(r["task"]))

    def fork_from(self, store: Store, r: dict) -> str | None:
        """A chat started from a job's reply box resumes a copy of the job's session (chat.fork),
        while its transcript is still there; otherwise it starts fresh with the job in its prompt."""
        t = store.read().get(r["task"])
        sid = ((t or {}).get("chat") or {}).get("fork")
        return sid if sid and not chat.is_incognito(t) and runner.transcript_exists(sid) else None

    def env(self, store: Store, r: dict, rep: dict | None = None) -> dict:
        """A chat's turn tells the todo CLI which chat it is (and whether a finished job woke it):
        jobs it files are followed (chatwake)."""
        return chatwake.env(store.read().get(r["task"]), rep)

    def settle(self, store: Store, r: dict, status: str, body: str) -> tuple | None:
        return settle(store, r["task"], r, status, body)

    def hand_back(self, store: Store, r: dict, body: str) -> tuple | None:
        return hand_back(store, r["task"], r, body, notify_too=True)

    def no_status(self, store: Store, r: dict, body: str) -> tuple | None:
        """No status line even after the one resume: handed back to Alex, as before 2c."""
        return hand_back(store, r["task"], r, (body + "\n\n(The run ended without a STATUS line, even "
                                               "when asked for one, so it was handed back.)").strip(), notify_too=True)

    def review(self, store: Store, r: dict, cfg: dict, status: str, body: str, round: int) -> dict | None:
        """The coordinator's review of a done run that would complete the task (coordinator.review),
        or of a hand-back (status needs-alex, or None: no status line) that would give the task to
        Alex (MTD-eoblin; cfg coord_handback). Shadow mode calls and records it but returns None.
        The record goes on r["reviews"] (saved at settle) and into the run's feed as a text step."""
        mode = review_mode(cfg)
        if mode == "off" or status not in ("done", "needs-alex", None):
            return None
        if status != "done" and not cfg.get("coord_handback", True):
            return None
        tasks = store.read()
        t = tasks.get(r["task"])
        if not t or "noreview" in t["tags"] or not would_complete(t, r):
            return None
        key, turn = r["key"], r.get("turn") or 0
        steps = [s for s in store.steps(run=key) if s["turn"] == turn]
        starts = [i for i, s in enumerate(steps) if s["kind"] == "start" and not s["data"].get("after_review")]
        steps = steps[starts[-1]:] if starts else steps   # this attempt's, not an earlier one's
        earlier = next((x["message"] for x in reversed(r["reviews"])
                        if x.get("round") == round - 1 and x["verdict"] == "send_back"), None) if round > 1 else None
        final = round > int(cfg.get("coord_review_rounds", 1) or 0)   # no send-backs left
        again = FOLLOW_UP_TAG not in t["tags"]
        rec = coordinator.review(t, tasks, r, steps, body, model=cfg["coord_model"], effort=cfg["coord_effort"],
                                 timeout=cfg["coord_timeout"], earlier=earlier,
                                 artifacts=[a for a in store.artifacts(task=t["id"]) if a["run"] == key],
                                 key=key, cwd=r.get("cwd"), runs=store.runs(), final=final, follow_up_ok=again,
                                 status=status)
        # Past the rounds the reviewer decides, it does not hand Alex a task with no question in it
        # (todo f4nq): a send-back is a follow-up, and a follow-up's own follow-up is an accept.
        if rec["verdict"] == "send_back" and final:
            rec.update(verdict="follow_up", title=coordinator.clip_end(rec["message"], coordinator.TITLE_MAX))
        if rec["verdict"] == "follow_up" and not again:
            rec.update(verdict="accept", reason=coordinator.clip_end(
                f"{rec['reason'] or 'Accepted'}. Still to do: {rec['message']}", coordinator.REASON_MAX), message="")
        rec.update(shadow=mode == "shadow", round=round)
        r["reviews"].append(rec)
        store.add_step(t["id"], key, "text", review_step_summary(rec), {"review": rec}, turn=turn)
        return None if mode == "shadow" else rec

    def follow_up(self, store: Store, r: dict, v: dict) -> str | None:
        """What the reviewer still wants after its send-backs, as a subtask of the task for Claude
        (todo f4nq). finish_done keeps an open Claude subtask open when it completes the task, and it
        runs next, in the task's folder. Returns its id (None when the task is gone)."""
        tid = r["task"]
        notes = (f"Filed by the reviewer of {tid} (run {r['key']}) after its send-backs were used up, "
                 f"instead of handing the task to Alex. The task was accepted; the result is in its notes.\n\n"
                 f"What is still missing: {v.get('message') or v.get('reason') or '?'}")
        with store.transaction("claude") as txn:
            t = txn.tasks.get(tid)
            if not t:
                return None
            kid = ops.add(txn, "Follow-up: " + (v.get("title") or v.get("message") or "finish the task")[:coordinator.TITLE_MAX],
                          parent=tid, assignee="claude", assignee_cwd=t.get("assignee_cwd") or r.get("root") or r.get("cwd"),
                          tags=[FOLLOW_UP_TAG], notes=notes)
        for x in reversed(r.get("reviews") or []):
            if x.get("round") == v.get("round"):
                x["follow_up"] = kid["id"]
                break
        return kid["id"]

    def review_prompt(self, store: Store, r: dict, message: str) -> str:
        t = store.read().get(r["task"])
        return REVIEW_PROMPT.format(title=t["title"] if t else r["title"], id=r["task"], message=message)

    def unit(self, key: str) -> str:
        return unit_name(key)

    def taken_back(self, store: Store, r: dict) -> None:
        """Stop takes the task back from Claude: assignee none, no needs-alex (Alex chose
        this), so giving it to Claude again starts a fresh run."""
        with store.transaction("web") as txn:
            t = txn.tasks.get(r["task"])
            if t and t["assignee"] == "claude" and not chat.is_chat(t):   # a chat stays Claude's
                ops.edit(txn, r["task"], assignee=None)

    # Looked up on this module at call time, so tests can replace them here.
    def notify(self, message: str, title: str, **extra) -> str | None:
        return push(message, title, **extra)

    def stop_unit(self, unit: str) -> None:
        stop_unit(unit)


TASKS = Tasks()


def run(key: str, *, store: Store | None = None) -> int:
    """Runs inside the transient unit: one claude -p for one task cycle, result written back."""
    store = store or Store()
    return runner.run(key, TASKS, readonly.run_cfg(store.runs().get(key), chat.run_cfg(store, key, config())), store)


def run_reply(key: str, *, store: Store | None = None) -> int:
    """Runs inside the transient unit: Alex's queued reply, as claude -p --resume."""
    store = store or Store()
    return runner.run_reply(key, TASKS, chat.run_cfg(store, key, config()), store)


def stop(store: Store, tid: str) -> tuple[str, str]:
    """Stop the task's running Claude run or reply (runner.stop): (run key, "stopped" or
    "finished"). A stopped run takes the task back from Claude with its session kept, so the
    reply box continues it; a stopped reply leaves the task as it is."""
    return runner.stop(store, tid, TASKS)


def deliver(store: Store, key: str, note: tuple | None) -> None:
    _deliver(store, key, note, push)


def push(message: str, title: str, **extra) -> str | None:
    """The phone push for a run (notify), then, for a task asked for by voice (`voice-reply`) or given a
    `speak:<room>` tag (settle puts its tags in extra["speak_tags"]), the same words out loud in the room
    Alex is in, outside quiet hours (voicereply.py, MTD-wckvgg, MTD-ulvi2n); a hand-back
    (extra["speak_ask"] = its task id) is asked on a satellite there, the answer replied to the task.
    Returns the push's error, as notify does."""
    tags = extra.pop("speak_tags", None)
    ask_task = extra.pop("speak_ask", None)
    err = notify(message, title, **extra)
    if tags:
        try:
            rec = speak_reply(tags, message, title, config(), ask_task)
            if rec:
                log(f"voice reply: {json.dumps(rec)}")
        except Exception as e:   # noqa: BLE001 - a speaker must never break a settle
            log(f"voice reply failed: {type(e).__name__}: {e}")
    return err


def speak_reply(tags, message: str, title: str, cfg: dict, ask_task: str | None = None) -> dict | None:
    return voicereply.reply(tags, message, title, cfg, ask_task=ask_task)   # a seam: tests replace it


def settle(store: Store, tid: str, r: dict, status: str, body: str) -> tuple | None:
    note = _settle(store, tid, r, status, body)
    t = store.read().get(tid)
    if note and t and voicereply.wants(t["tags"]):
        extra = {**(note[2] if len(note) > 2 else {}), "speak_tags": list(t["tags"])}
        if r.get("status") == "handed_back":   # a question for Alex: asked aloud where a satellite can hear
            extra["speak_ask"] = tid
        note = (note[0], note[1], extra)
    return note


def _settle(store: Store, tid: str, r: dict, status: str, body: str) -> tuple | None:
    if status == "chat":
        return finish_chat(store, tid, r, body)
    if status == "done":
        return finish_done(store, tid, r, body)
    if status == "yours":
        return finish_yours(store, tid, r, body)
    if status == "needs-write":
        return requeue_write(store, tid, r, body)
    if status == "needs-opus":
        return requeue_opus(store, tid, r, body)
    return hand_back(store, tid, r, body, notify_too=True)


def note_entry(body: str) -> str:
    text = body if len(body) <= NOTE_MAX else body[:NOTE_MAX].rstrip() + " [...]"
    return f"[{dt.date.today().isoformat()} Claude] {text}"


def add_note(notes: str, entry: str) -> str:
    return (notes.rstrip() + "\n\n" + entry) if notes.strip() else entry




def job_push(tid: str, buttons: list[tuple[str, str, bool]]) -> dict:
    """notify() extras for a Claude task: one notification per task (a later push replaces it), a
    tap opens its page, buttons (action prefix, label, text input) plus Open. HA's automation
    magictodo_notification_action handles MAGICTODO_REPLY_<id> and MAGICTODO_SEEN_<id>."""
    url = ref_url(f"task:{tid}")
    acts = [{"action": f"{p}{tid}", "title": label, **({"behavior": "textInput"} if text else {})}
            for p, label, text in buttons]
    acts.append({"action": "URI", "title": "Open", "uri": url})
    return {"tag": f"magictodo-job-{tid}", "url": url, "actions": acts}


def still_to_come(tasks: dict, tid: str, today: dt.date | None = None) -> frozenset[str]:
    """Open subtasks finishing task tid must leave open, with the subtasks between them and tid:
    Claude's (Alex gave them during the run; they run next as follow-ups, todo s66v) and hidden
    ones (hide-until later: a date or a timer brings them back, e.g. a one-shot timer that assigns a
    call to Claude on Monday; ticking them meant it never ran, MTD-vql7id)."""
    today = today or dt.date.today()
    keep = {d["id"] for d in descendants(tasks, tid) if d["status"] == "open" and not d["archived"]
            and (d["assignee"] == "claude" or is_hidden(d, today))}
    for k in list(keep):
        for a in ancestors(tasks, k):
            if a["id"] == tid:
                break
            keep.add(a["id"])
    return frozenset(keep)


def subtasks_said(tasks: dict, tid: str, keep: frozenset[str]) -> str:
    """A line for the result: which open subtasks finishing tid ticks and which it leaves open
    (MTD-vql7id), so the result never hides a step that got ticked. "" when it has none."""
    open_ = [d for d in descendants(tasks, tid) if d["status"] == "open" and not d["archived"]]
    if not open_:
        return ""
    def names(ds):
        return ", ".join(f"“{d['title'][:60]}” ({d['id']})" for d in ds)
    ticked = [d for d in open_ if d["id"] not in keep]
    left = [d for d in open_ if d["id"] in keep]
    parts = ([f"ticked with it: {names(ticked)}"] if ticked else []) + \
            ([f"left open, still to come: {names(left)}"] if left else [])
    return "\n\nSubtasks " + "; ".join(parts) + "."


def finish_done(store: Store, tid: str, r: dict, body: str) -> tuple:
    """Write the result and complete the task; returns the notification to deliver()."""
    with store.transaction("claude") as txn:
        t = txn.tasks[tid]
        # Complete it unless it already is (Claude told not to, but a done task can't be redone,
        # and a repeating one that already rolled forward must not roll twice).
        later = frozenset()
        if completing := would_complete(t, r):
            later = still_to_come(txn.tasks, tid)
            body = body.rstrip() + subtasks_said(txn.tasks, tid, later)
        ops.edit(txn, tid, assignee_result=body[:RESULT_MAX], notes=add_note(t["notes"], note_entry(body)),
                 tags=[g for g in t["tags"] if g != NEEDS_TAG])   # an answered hand-back
        if completing:
            ops.complete(txn, tid, keep=later)
    r["status"] = "done"
    title = store.read()[tid]["title"]
    if "backlog" in t["tags"]:
        return None   # a Pebble backlog run that finished (backlog.py): no push; a hand-back still pushes
    # Reply too: a follow-up question or more to do continues the same session (todo epgv).
    return first_line(body), f"Claude did: {title}", job_push(tid, [("MAGICTODO_REPLY_", "Reply", True),
                                                                    ("MAGICTODO_SEEN_", "Read", False)])


def finish_chat(store: Store, tid: str, r: dict, body: str) -> tuple | None:
    """A chat turn ended (docs/chat.md "Settle"): the run is done with outcome chat; the task stays open
    and Claude's, nothing is completed, noted or handed back. One quiet push, only when the turn took
    chat_push_after_s or more (a short one is watched live); a chat he last spoke to from the watch pushes
    every answer, whole, with a Reply button (docs/watch-chat.md)."""
    r["status"] = "done"
    r["outcome"] = "chat"
    if r.get("incognito"):
        return None   # an incognito chat's words never go to the phone's notification history
    t = store.read()[tid]
    last = next((x for x in reversed(r.get("replies") or []) if x["status"] == "done"), None)
    if last and last.get("wake") and not (t.get("chat") or {}).get("wrist"):   # a job it filed finished
        # (chatwake): he isn't watching, so always push (a wrist chat pushes every answer whole, below)
        return (first_line(body), f"Claude: {t['title']}",
                {**job_push(tid, [("MAGICTODO_REPLY_", "Reply", True)]), "tag": f"magictodo-chat-{tid}"})
    if (t.get("chat") or {}).get("wrist"):   # he spoke from the watch: every answer, whole, with a spoken Reply
        return (chat.wrist_text(body), f"Claude: {t['title']}",
                {**job_push(tid, [("MAGICTODO_REPLY_", "Reply", True)]), "tag": f"magictodo-chat-{tid}"})
    if (r.get("turn_s") or 0) < float(config().get("chat_push_after_s", 60)):
        return None
    url = ref_url(f"task:{tid}")
    return (f"Claude replied: {first_line(body)}", t["title"],
            {"tag": f"magictodo-chat-{tid}", "url": url, "actions": [{"action": "URI", "title": "Open", "uri": url}]})


def finish_yours(store: Store, tid: str, r: dict, body: str) -> tuple:
    """STATUS: yours (a watch capture that is Alex's own to-do): the task stays open as his, no
    assignee, no needs-alex; the run is done with outcome yours. One quiet push."""
    with store.transaction("claude") as txn:
        t = txn.tasks[tid]
        ops.edit(txn, tid, assignee=None, assignee_result=body[:RESULT_MAX],
                 notes=add_note(t["notes"], note_entry(body)),
                 tags=[g for g in t["tags"] if g != NEEDS_TAG])
    r["status"] = "done"
    r["outcome"] = "yours"
    title = store.read()[tid]["title"]
    return first_line(body), f"Filed for you: {title}", job_push(tid, [])


def hand_back(store: Store, tid: str, r: dict, body: str, notify_too: bool) -> tuple | None:
    """Give the task back to Alex (result in its notes, tag needs-alex); returns the
    notification to deliver(), or None."""
    with store.transaction("claude") as txn:
        t = txn.tasks[tid]
        ops.edit(txn, tid, assignee=None, tags=[*(g for g in t["tags"] if g != NEEDS_TAG), NEEDS_TAG],
                 assignee_result=body[:RESULT_MAX], notes=add_note(t["notes"], note_entry(body)))
        title = t["title"]
    r["status"] = "handed_back"
    r["handed_back_seq"] = r.get("seq")
    r.setdefault("result", body[:2000])
    return (first_line(body), f"Claude needs you: {title}",
            job_push(tid, [("MAGICTODO_REPLY_", "Reply", True)])) if notify_too else None


# --- status ------------------------------------------------------------------

def status(store: Store | None = None) -> int:
    cfg = config()
    st = {"runs": (store or Store()).runs()}
    used = launches_on(st["runs"], dt.date.today())
    going = [r for r in st["runs"].values() if r["status"] == "running"]
    print(f"{len(going)} of {cfg['max_parallel']} running; "
          f"{used} launches today; pace (display only): {pace.state(cfg)['reason']}")
    for key, r in [(k, r) for k, r in st["runs"].items() if not r.get("job")][-10:]:   # job runs: `todo job show`
        print(f"  {r['starts'][-1] if r.get('starts') else '?':<19} {r['status']:<12} "
              f"attempt {r['attempts']}  {key}  {r['title'][:50]}")
        if r.get("result"):
            print(f"      {first_line(r['result'])[:100]}")
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="todo-dispatch", description="run tasks assigned to Claude")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("poll")
    p.add_argument("--dry-run", action="store_true")
    sub.add_parser("status")
    for name in ("_run", "_reply"):
        sub.add_parser(name).add_argument("key")
    a = ap.parse_args(argv)
    try:
        if a.cmd == "status":
            return status()
        if a.cmd == "_run":
            return run(a.key)
        if a.cmd == "_reply":
            return run_reply(a.key)
        return poll(a.dry_run)
    except TodoError as e:
        log(f"ERROR {e}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
