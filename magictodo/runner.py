"""The runner: one unattended `claude -p` session, from its transient unit to its outcome.

Extracted from dispatch.py (Jobs 2a, MTD-je2kg6) so that dispatch and the Claude jobs of
docs/claude-automations-design.md share one runner. It knows how to start and stop a run's
systemd unit, build Claude's environment and command line, stream Claude's stream-json events
into the steps table, read the outcome from the final message, continue a session with a reply
(`claude -p --resume`), and Stop a run. What a run is *for* is the caller's: an `Owner`
(dispatch's is a to-do task) writes the prompt and decides what done, needs-alex and giving up
mean (dispatch completes the task or hands it back to Alex).

Run records live in the runs table (store.py), keyed by run key; `r["task"]` is the id the steps
are filed under. Prompts and Claude's raw output go to ~/.local/share/magic-todo/dispatch/logs/.
"""

from __future__ import annotations

import datetime as dt
import json
import os
import re
import secrets
import subprocess
from pathlib import Path

from . import artifacts, billing, metrics, projstate, taskmodel
from .model import TodoError
from .nl import notify, state_dir
from .store import PROJECT_ROOT, Store, default_data_dir

TODO = PROJECT_ROOT / "bin" / "todo"
PYTHON = PROJECT_ROOT / "venv" / "bin" / "python"
# systemd user units get a bare environment; claude, pb (nvm) and cargo tools must be findable.
RUN_PATH = ":".join([
    str(TODO.parent),
    str(Path.home() / ".local/bin"),
    str(Path.home() / ".nvm/versions/node/v22.17.0/bin"),
    str(Path.home() / ".cargo/bin"),
    "/usr/local/bin", "/usr/bin", "/bin",
])
TEXT_MAX = 8000     # assistant text kept per step
PREVIEW_MAX = 400   # tool input / output kept per step
STEPS_MAX = 600     # steps stored per turn; the rest are counted, not stored
WRITE_TOOLS = ("Write", "Edit", "MultiEdit", "NotebookEdit")
STOP_TIMEOUT = 30   # seconds systemctl may take to stop the unit
COMPACT_WINDOW = 200_000   # dispatch.json compact_window's default (claude_env)
# Said to every unattended session (dispatch's prompt and a job's footer): context costs every turn.
LEAN = """\
- Keep this session's own context small: every step re-reads all of it. Hand wide searches, bulk
  reading, log digging and mechanical edits to subagents (the cheapest model that can do each) and
  keep only their conclusions; don't re-read big files or dump whole logs. Past about 200k tokens the
  session is compacted automatically, so keep what you will need later in the subtasks or notes.
"""

# Every unattended session magic-todo starts, in every project (Alex, 2026-11-18, todo 6e9b):
# "i'd rather it just work and not ask me things. we can iterate later. just deliver an mvp."
DECIDE = """\
- Deliver a working MVP and don't ask Alex (his standing default, 2026-11-18: "i'd rather it just
  work and not ask me things. we can iterate later"). Make design, product and wording calls
  yourself with the recommended default, write each choice down (a doc, the commit message or your
  final message) and ship; it gets iterated later. Stop for Alex (an `Ask Alex:` ticket, or
  needs-alex) only for what truly needs him: his hands or his phone, spending money, anything
  binding or irreversible, contacting people beyond the trust rules in ~/.claude/CLAUDE.md, making
  something reachable from the public internet, or what the project's CLAUDE.md says needs him
  first (those safety rules still win). An open `Ask Alex:` ticket you come across that only asks
  a preference (design, wording, which option): take its recommended default, close it with a
  comment saying so, and carry on with the work it held up.
- Close the loops before you report (Alex, 2026-11-25, todo h2da: "anticipate any follow up
  questions etc and just have them already answered"). Never end with "I didn't check X, want me
  to?" or "should I also...?". Work out what he would ask next, check it now and put the answer in
  your final message. Leave open only what truly needs him (the rule above) or waits on a date or
  an outside reply, and say what it is and why.
"""

# Sessions started from a to-do task (todo-dispatch), on top of DECIDE (Alex, 2026-11-18, todo 8x09):
# "in general look at queued tickets to see if any of it is relevant to you."
QUEUE = """\
- Look at the queue before you start and again when you decide where to stop: the Claude tasks
  waiting or running (`{todo} list --assigned claude`) and the project's open Pebble tickets
  (`pb ready -P`, `pb list --status blocked`, if the folder has a .pebble). Fold in or link what
  overlaps (a note on the related task: `{todo} edit <id> --add-note "..."`; a ticket comment),
  and don't redo what another task or ticket owns. Few jobs run per project at once (one per
  folder unless the project opts into parallel jobs), so others may be waiting on this one:
  deliver and finish rather than hold the folder for hours; file what is left as tickets or subtasks.
- Build on past work (todo 3rkw): before research, an errand or a fix, run `{todo} search <2-3 key
  words>`: earlier tasks (done and archived too) with what they found, the files they made and
  where the work is. Start from those rather than redo them. What you make that is worth keeping
  (a report, research notes, gathered data, a how-to) goes in Drive under `life/`: the project's
  folder, or for a one-off the `life/` area it belongs to (e.g. `life/house/...`), named with an
  ARTIFACT line. A scratch folder (`~/.local/share/magic-todo/work/<id>`) is outside Drive and
  nothing indexes its files. A memory you save from a scratch folder is life/'s, shared by all.
"""


def log(msg: str) -> None:
    print(f"{dt.datetime.now():%Y-%m-%d %H:%M:%S} {msg}", flush=True)


def ddir() -> Path:
    return state_dir() / "dispatch"


def claude_bin() -> str:
    return os.environ.get("MAGICTODO_CLAUDE", "claude")


def state_lock(store: Store):
    """Read-modify-write of the run records (the runs table; the poller and the runner both
    write it) in one database transaction. Task transactions opened inside it join it."""
    return store.dispatch_state()


class Gone(Exception):
    """What the run was for no longer exists (Owner.prepare raises it); the run fails."""


class Owner:
    """What a run is for. The runner calls these; dispatch's owner is a to-do task.

    `settle` and `hand_back` run inside the state transaction with the run record `r` and
    return the (message, title) notification to send once it is committed, or None."""

    def prepare(self, store: Store, r: dict, cfg: dict) -> tuple[str, str | None]:
        """(prompt, model) for the run's first turn; raises Gone when there is nothing to run."""
        raise NotImplementedError

    def reply_prompt(self, store: Store, r: dict, rep: dict) -> tuple[str, str]:
        """(prompt, title) for Alex's reply `rep` to the run."""
        raise NotImplementedError

    def settle(self, store: Store, r: dict, status: str, body: str) -> tuple | None:
        """The session ended with STATUS `status` and final text `body`."""
        raise NotImplementedError

    def hand_back(self, store: Store, r: dict, body: str) -> tuple | None:
        """Out of attempts: give the work back to Alex with `body` as the reason."""
        raise NotImplementedError

    def no_status(self, store: Store, r: dict, body: str) -> tuple | None:
        """The session ended cleanly but without a STATUS line, even after being asked once
        (the contract's resume). Inside the state transaction, like settle."""
        raise NotImplementedError

    def is_chat(self, store: Store, r: dict) -> bool:
        """A chat (chat.py): no status line is asked for, no review, and settle gets status "chat"."""
        return False

    def fork_from(self, store: Store, r: dict) -> str | None:
        """A session the run's first turn starts as a copy of (--resume <it> --fork-session), or None."""
        return None

    def env(self, store: Store, r: dict, rep: dict | None = None) -> dict:
        """Extra environment for claude in this run's turn (rep: the reply it answers)."""
        return {}

    def status_prompt(self) -> str:
        """What the one resume for a missing status line says."""
        return STATUS_PROMPT

    def review(self, store: Store, r: dict, cfg: dict, status: str, body: str, round: int) -> dict | None:
        """Review a session that ended `done` (coordinator.py), before it settles and outside the
        state lock. `r` is a copy of the run record with `key`, `turn` and this turn's refusals; a
        review record appended to r["reviews"] is saved on the run at settle. Returns None or a
        verdict {"verdict": "accept"|"send_back"|"follow_up"|"alex", "reason", "message"}. Default:
        no review (jobs are never reviewed)."""
        return None

    def follow_up(self, store: Store, r: dict, v: dict) -> str | None:
        """File what a review still wants after its send-backs as new work for Claude (dispatch: a
        subtask); returns its id, or None when nothing was filed. Default: nothing."""
        return None

    def review_prompt(self, store: Store, r: dict, message: str) -> str:
        """What the resume after a send-back says."""
        raise NotImplementedError

    def reply_model(self, store: Store, r: dict) -> str | None:
        """The model a reply turn resumes the session on: by default what the run started on."""
        return r.get("model")

    def effort(self, store: Store, r: dict, cfg: dict) -> str | None:
        """The --effort for the run's first turn (replies keep it); None = claude's own setting."""
        return cfg.get("effort")

    def unit(self, key: str) -> str:
        """The transient unit's name for run `key` (Stop falls back to it for an old record)."""
        raise NotImplementedError

    def taken_back(self, store: Store, r: dict) -> None:
        """Alex pressed Stop on a run (not a reply); called inside the state transaction."""

    def notify(self, message: str, title: str, **extra) -> str | None:
        return notify(message, title, **extra)

    def stop_unit(self, unit: str) -> None:
        stop_unit(unit)


# --- the transient unit ------------------------------------------------------------

ALIVE_STATES = ("active", "activating", "deactivating", "reloading")


def unit_state(unit: str) -> str | None:
    """The unit's ActiveState ("inactive" when it doesn't exist), or None when systemd can't be
    asked (the user bus dropped: "Transport endpoint is not connected", a hung systemctl)."""
    try:
        r = subprocess.run(["systemctl", "--user", "show", "-p", "ActiveState", "--value", unit],
                           capture_output=True, text=True, timeout=20)
    except (OSError, subprocess.TimeoutExpired):
        return None
    if r.returncode != 0:
        return None
    return r.stdout.strip() or None


def unit_active(unit: str) -> bool:
    """Whether the unit is (or may be) still running. Can't tell counts as running: a live run
    once read as gone on one bus hiccup was relaunched into "unit already exists" and given up
    on while it worked on (todo s4v6). The next poll asks again."""
    state = unit_state(unit)
    return state is None or state in ALIVE_STATES


# The slice every Claude run and job run goes in: one shared CPU/memory budget (systemd/todoruns.slice,
# docs/cpu-budget.md, todo hjhf).
RUN_SLICE = "todoruns.slice"


def start_unit(unit: str, cwd: Path, max_runtime: str, module_args: list[str],
               env: dict | None = None) -> None:
    """Start transient unit `unit` running `python -m <module_args>` in `cwd` (`env`: more
    variables, e.g. a job run's MAGICTODO_JOB)."""
    cmd = ["systemd-run", "--user", "--collect", "--quiet", f"--unit={unit}",
           f"--property=RuntimeMaxSec={max_runtime}",
           "--property=Nice=10",   # background: the app server and Alex's own work go first (todo 6dwr)
           f"--slice={RUN_SLICE}",  # all runs together capped at 8 of 12 cores (todo hjhf)
           f"--working-directory={cwd}",
           *(f"--setenv={k}={v}" for k, v in unit_env(env).items()),
           str(PYTHON), "-m", *module_args]
    subprocess.run(cmd, check=True, timeout=60)


def mark_claude_started(store: Store, key: str) -> None:
    """Record on the run that its runner got as far as starting claude. A launch puts
    `claude_started: None` on the record; a unit that dies with it still None died before claude ran,
    which is the dispatcher's fault, not the job's (dispatch.launch_fault)."""
    with state_lock(store) as box:
        rr = box["state"]["runs"].get(key)
        if rr is not None and "claude_started" in rr:
            rr["claude_started"] = dt.datetime.now().isoformat(timespec="seconds")


def unit_tail(unit: str) -> str:
    """Best effort: why a run unit died, from its journal (the last error line, else the last line)."""
    try:
        out = subprocess.run(["journalctl", "--user", "-u", unit, "-n", "30", "-o", "cat", "--no-pager"],
                             capture_output=True, text=True, timeout=10).stdout
    except Exception:   # noqa: BLE001
        return ""
    lines = [x.strip() for x in out.splitlines() if x.strip()]
    errs = [x for x in lines if re.match(r"^[\w.]*(Error|Exception|Fault|Exit)\b", x)]
    return (errs or lines or [""])[-1][:300]


def unit_env(env: dict | None = None) -> dict:
    """The whole environment a run unit gets (systemd user units start bare). Tests that start a
    real runner process use it too."""
    return {"PATH": RUN_PATH, "HOME": str(Path.home()), "MAGICTODO_DATA": str(default_data_dir()),
            "MAGICTODO_STATE": str(state_dir()), "PYTHONPATH": str(PROJECT_ROOT), **(env or {})}


def stop_unit(unit: str) -> None:
    """Stop the run's transient unit: SIGTERM to the runner and claude (then SIGKILL)."""
    subprocess.run(["systemctl", "--user", "stop", unit], timeout=STOP_TIMEOUT,
                   capture_output=True, text=True)


# --- claude's environment, command line and final message ------------------------

def compact_window() -> int:
    """dispatch.json's compact_window (0: leave it to claude); COMPACT_WINDOW when unreadable."""
    try:
        from .dispatch import config
        return int(config().get("compact_window", COMPACT_WINDOW) or 0)
    except Exception:   # noqa: BLE001
        return COMPACT_WINDOW


def claude_env() -> dict:
    env = {k: v for k, v in os.environ.items() if k != "ANTHROPIC_API_KEY"}   # stay on the Max plan
    # claude -p otherwise kills background subagents 10 min after its last turn and still exits 0;
    # RuntimeMaxSec bounds the wait instead.
    env["CLAUDE_CODE_PRINT_BG_WAIT_CEILING_MS"] = "0"
    # Compact long sessions at this context size instead of the model's whole window (1M on Opus):
    # each turn re-reads the context, so a 300k session costs ~6x a 50k one per step. Unset by Alex
    # in the environment = ours; set = his.
    win = compact_window()
    if win and "CLAUDE_CODE_AUTO_COMPACT_WINDOW" not in env:
        env["CLAUDE_CODE_AUTO_COMPACT_WINDOW"] = str(win)
    tok = Path.home() / ".config/claude/oauth-token"   # long-lived token from `claude setup-token`
    if not env.get("CLAUDE_CODE_OAUTH_TOKEN") and tok.is_file() and tok.read_text().strip():
        env["CLAUDE_CODE_OAUTH_TOKEN"] = tok.read_text().strip()
    env["PATH"] = f"{TODO.parent}:{env.get('PATH') or RUN_PATH}"
    if env.get("MTD_SHARE"):   # a run in a Sapling share (share.py): pb shim first; its own code imports
        env["PATH"] = f"{env['MTD_SHARE_BIN']}:{env['PATH']}"
        env["PYTHONPATH"] = env.pop("MTD_SHARE_PYTHONPATH", "") or env["MTD_SHARE"]   # .todo-parallel.json env wins
    env["MAGICTODO_DATA"] = str(default_data_dir())
    env["MAGICTODO_SOURCE"] = "claude"
    return env


def claude_cmd(prompt: str, cfg: dict, model: str | None, resume: str | None = None,
               fork: bool = False) -> list[str]:
    # A read-only run's bubblewrap prefix (readonly.wrap, MTD-riuem8): the folder it runs beside is read-only.
    cmd = [*(cfg.get("wrap") or []), claude_bin(), "-p", prompt, "--output-format", "stream-json", "--verbose",
           "--permission-mode", cfg["permission_mode"]]
    if resume:
        cmd += ["--resume", resume] + (["--fork-session"] if fork else [])
    if model:
        cmd += ["--model", model]
    if cfg.get("effort"):
        cmd += ["--effort", cfg["effort"]]
    if cfg.get("thinking_display", "summarized"):   # null in the config turns it off
        # Without it claude -p streams thinking blocks with empty text. Summaries are what the chat's
        # "thinking" line and the activity timeline show (todo ergx).
        cmd += ["--thinking-display", cfg.get("thinking_display", "summarized")]
    return cmd + list(cfg.get("extra_args") or [])   # a job's --disallowedTools, --max-budget-usd


# done | needs-alex | blocked <what> (jobs; dispatch hands a blocked run back like needs-alex)
# | yours (dispatch only: the words are Alex's own to-do; a job treats it as needs-alex)
# | needs-write <what> (dispatch's read-only lane, readonly.py: queue it again with write access)
# | needs-opus <what> (dispatch, taskmodel.py: a run put on a cheap model asks to continue on Opus)
STATUS_RE = re.compile(r"^\W*STATUS:\s*(done|needs[- ]alex|needs[- ]write|needs[- ]opus|blocked|yours)\b\W*(.*?)\W*$", re.I)
NEEDS_WRITE = "Needs to write: "
NEEDS_OPUS = "Needs Opus: "   # taskmodel.NEEDS_OPUS


def parse_result(text: str) -> tuple[str | None, str]:
    """(status, text without the status line and the ARTIFACT lines). status is 'done',
    'needs-alex', 'yours', 'blocked' (what is missing goes on the end of the text), 'needs-write'
    (likewise: what it would change), 'needs-opus' (likewise: what is hard) or None."""
    text = artifacts.parse(text)[0]   # ARTIFACT: lines are stored apart (record_artifacts), not shown
    lines = text.rstrip().splitlines()
    for i in range(len(lines) - 1, -1, -1):
        if not lines[i].strip():
            continue
        m = STATUS_RE.match(lines[i].strip())
        if m:
            word = m.group(1).lower()
            status = {"done": "done", "blocked": "blocked", "yours": "yours"}.get(word, "needs-alex")
            if word.startswith("needs") and "write" in word:
                status = "needs-write"
            if word.startswith("needs") and "opus" in word:
                status = "needs-opus"
            body = "\n".join(lines[:i]).strip()
            if status == "blocked" and m.group(2):
                body = (body + f"\n\nBlocked: {m.group(2)}").strip()
            elif status == "needs-write" and m.group(2):
                body = (body + f"\n\n{NEEDS_WRITE}{m.group(2)}").strip()
            elif status == "needs-opus" and m.group(2):
                body = (body + f"\n\n{NEEDS_OPUS}{m.group(2)}").strip()
            elif status not in ("blocked", "needs-write", "needs-opus") and m.group(2):
                break   # "STATUS: done, mostly" is not a status line
            return status, body
        break
    return None, text.strip()


def first_line(text: str) -> str:
    for ln in text.splitlines():
        ln = ln.strip().strip("#*`").strip()
        if ln:
            return ln[:200]
    return "(no result text)"


# --- the outcome contract beyond STATUS (Jobs 2c, MTD-trn59c) -----------------------------

STATUS_PROMPT = """\
Your last message did not end with a status line. Do not do any more work and do not send or
change anything. Reply with only your final status line, exactly one of:
STATUS: done
STATUS: needs-alex
"""

# A refused tool call: a guard (`gmail`, webdrive: "REFUSED ..."), a deny rule ("Permission to use
# Bash with command ... has been denied"), or the sandbox (<sandbox_violations>, or a shell write
# outside the job's folders: "read-only file system"). A plain shell "Permission denied" (a file
# mode) is not one. The sandbox's network denials come back in a tool result that is not an error,
# so <sandbox_violations> is looked for in every tool result (SANDBOX_RE).
REFUSAL_RE = re.compile(r"\bREFUSED\b|has been denied|<sandbox_violations>|read-only file system", re.I)
SANDBOX_RE = re.compile(r"<sandbox_violations>")
REFUSALS_KEPT = 20
TRIP_REFUSALS = 3   # this many in one job run trip the job
# A refusal that trips the job at once: the gmail guard's loop cap. The guard trips the job itself
# through `bin/todo-job trip`, which cannot reach the registry from inside the sandbox, so the
# runner trips on the line too (MTD-qzt8at, 2026-11-19).
GUARD_TRIP_RE = re.compile(r"REFUSED, NOT SENT: loop cap|is now tripped \(paused\)")


def result_refusals(ev: dict, seen: set, errors: dict | None = None) -> list[dict]:
    """Refusals the final `result` event reports: permission_denials, and <sandbox_violations>
    in the result text. `seen`: tool_use ids already counted. `errors`: tool_use id -> the error
    text the session saw, used as the detail. A permission denial is not always a deny rule:
    Claude Code's own shell check also refuses a command it cannot parse safely ("can't be sure it
    read this command the way the shell will"), even in bypassPermissions (todo 7xa9)."""
    out = []
    errors = errors or {}
    for d in ev.get("permission_denials") or []:
        if not isinstance(d, dict) or d.get("tool_use_id") in seen:
            continue
        name, inp = d.get("tool_name", "?"), d.get("tool_input") or {}
        said = (errors.get(d.get("tool_use_id")) or "").strip()
        out.append({"id": d.get("tool_use_id"), "tool": name, "summary": tool_summary(name, inp),
                    "detail": clip(said, 300) if said
                    else "refused by Claude Code's permission check (a deny rule or its shell-safety check)"})
    m = re.search(r"<sandbox_violations>(.*?)(</sandbox_violations>|$)", str(ev.get("result") or ""), re.S)
    if m:
        out.append({"id": None, "tool": "sandbox", "summary": "sandbox violation",
                    "detail": clip(m.group(1).strip(), 300)})
    return out


QUOTA_RE = re.compile(r"usage limit|limit reached|hit your limit|rate[ _-]?limit(ed|_error)?\b|\b429\b", re.I)


def quota_until(res: dict) -> str | None:
    """When a failed session failed on the plan's usage limit: the reset time (local ISO), else
    None. Read from the stream's rate_limit_event ("rejected", resetsAt) or the error text; an
    unknown reset time counts as an hour from now."""
    info = res.get("rate_limit") or {}
    out = res.get("out") or {}
    try:
        err = Path(res["stderr"]).read_text()[-2000:]
    except (OSError, KeyError, TypeError):
        err = ""
    text = f"{out.get('result') or ''}\n{out.get('subtype') or ''}\n{err}"
    if info.get("status") != "rejected" and not QUOTA_RE.search(text):
        return None
    reset = info.get("resetsAt")
    if not reset:
        m = re.search(r"\|(\d{10})\b", text)   # "Claude AI usage limit reached|<epoch>"
        reset = int(m.group(1)) if m else None
    when = dt.datetime.fromtimestamp(reset) if reset else dt.datetime.now() + dt.timedelta(hours=1)
    return when.astimezone().isoformat(timespec="seconds")


def boot_time() -> dt.datetime | None:
    """When this machine booted (local time, from /proc/stat btime), or None if unreadable."""
    try:
        for line in Path("/proc/stat").read_text().splitlines():
            if line.startswith("btime "):
                return dt.datetime.fromtimestamp(int(line.split()[1]))
    except (OSError, ValueError, IndexError):
        pass
    return None


def rebooted_since(stamp: str | None) -> bool:
    """Whether the machine booted after `stamp` (a local ISO time, e.g. when a run started)."""
    boot = boot_time()
    if not boot or not stamp:
        return False
    try:
        return boot > dt.datetime.fromisoformat(stamp).replace(tzinfo=None)
    except ValueError:
        return False


def transcript_exists(session_id: str | None) -> bool:
    """Whether claude still has this session's transcript (<config>/projects/<cwd slug>/<id>.jsonl),
    so `--resume` can load it. Globs over every project folder rather than computing the slug."""
    if not session_id or not re.fullmatch(r"[0-9A-Za-z_-]+", session_id):
        return False
    base = Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude") / "projects"
    try:
        return any(base.glob(f"*/{session_id}.jsonl"))
    except OSError:
        return False


# The stderr of `claude --resume <id>` when the session can't be loaded.
NO_SESSION_RE = re.compile(r"no conversation found|session.{0,40}(not found|could not be (loaded|found))", re.I)


def quota_block(runs: dict, now: dt.datetime | None = None) -> str | None:
    """The latest usage-limit reset still ahead, from any run (dispatch's or a job's), or None.
    While it is ahead nothing new is started: the plan is out of quota for everyone."""
    now = (now or dt.datetime.now()).astimezone()
    ahead = []
    for r in runs.values():
        q = r.get("quota_until")
        if not q:
            continue
        try:
            t = dt.datetime.fromisoformat(q)
        except ValueError:
            continue
        if t.astimezone() > now:
            ahead.append(t.astimezone())
    return max(ahead).isoformat(timespec="seconds") if ahead else None


def retry_delay_min(attempts: int, base_min: float) -> float:
    """Backoff after `attempts` failed attempts: base, 4x, 16x (15 min, 1 h, 4 h by default)."""
    return base_min * 4 ** max(0, attempts - 1)


def merge_turns(first: dict, second: dict) -> dict:
    """A session's stream_claude() result and that of its status resume, as one."""
    out = dict(second["out"] or {})
    return {**second, "out": out, "usd": (run_usd(first) or 0) + (run_usd(second) or 0),
            "session_id": second["session_id"] or first["session_id"],
            "refusals": first["refusals"] + [x for x in second["refusals"]
                                             if not x.get("id") or x["id"] not in {y.get("id") for y in first["refusals"]}],
            "rate_limit": second.get("rate_limit") or first.get("rate_limit")}


def ask_status(store: Store, key: str, owner: "Owner", cfg: dict, model: str | None, res: dict,
               body: str, tid: str, turn: int, cwd: Path, stem: str) -> tuple[dict, str | None, str]:
    """The contract's one resume: the session ended without a status line, so continue it once
    asking only for the line. Returns (merged result, status or None, body)."""
    store.add_step(tid, key, "text", "No STATUS line: asking the session for one (once)",
                   {"status_resume": True}, turn=turn)
    res2 = stream_claude(store, key, tid, turn, claude_cmd(owner.status_prompt(), cfg, model,
                                                           resume=res["session_id"]), cwd, f"{stem}-status")
    ok2, status2, body2, _ = outcome(res2)
    merged = merge_turns(res, res2)
    if ok2 and status2:
        extra = body2.strip()
        return merged, status2, (body + ("\n\n" + extra if extra and extra not in body else "")).strip()
    return merged, None, body


REVIEWS_KEPT = 5     # review records kept on a run
STOPPED = object()   # review_done: Alex pressed Stop during a send-back turn
REVIEWED = ("done", "needs-alex", None)   # the endings review_done reviews (None: no status line)
HANDBACK_NUDGE = """
(You handed this task back to Alex. His standing rule: make the call yourself with your recommended
default, write it down, and finish. End STATUS: needs-alex only for what truly needs him: his hands
or phone, a login only he has, money, something binding or irreversible, contacting someone.)"""


def review_done(store: Store, key: str, owner: "Owner", cfg: dict, model: str | None, res: dict,
                status: str | None, body: str, tid: str, turn: int, cwd: Path, stem: str, ok: bool = True):
    """The coordinator's review of a session that ended done, or that hands the task back to Alex
    (needs-alex, or `ok` with no status line even when asked: MTD-eoblin) (docs/orchestrator.md
    "Review"), in the unit, outside the state lock. Done: accept settles as usual; alex hands back
    with "Review: <reason>" on top. A hand-back: alex hands back as before (the run's own message);
    accept settles done with the reviewer's reason at the end. Either: send_back resumes the same
    session at once with the reviewer's message (stem <stem>-review<n>; a hand-back's with
    HANDBACK_NUDGE) and reviews its new answer. follow_up (the reviewer's answer once the
    cfg["coord_review_rounds"] send-backs are used up; a send_back then counts as one) settles done
    with the caveat at the end of the result and what is missing filed by owner.follow_up (todo
    f4nq: decide, don't hand Alex a task with no question). A resumed turn that fails or gives no
    status line is a follow_up on the first result. Returns (res, status, body, review records or
    None), or STOPPED."""
    if not ok or status not in REVIEWED:
        return res, status, body, None
    snap = json.loads(json.dumps(store.runs().get(key) or {}))
    seen = {x.get("summary") for x in snap.get("refusals") or []}
    snap.update(key=key, turn=turn, reviews=list(snap.get("reviews") or []),
                refusals=[*(snap.get("refusals") or []),
                          *({k: v for k, v in x.items() if k != "id"} for x in res["refusals"] if x.get("summary") not in seen)],
                refusal_count=snap.get("refusal_count", 0) + len(res["refusals"]))
    before = len(snap["reviews"])
    rounds, n, first = int(cfg.get("coord_review_rounds", 1) or 0), 0, body
    while status in REVIEWED:
        handback = status != "done"
        v = owner.review(store, snap, cfg, status, body, n + 1)
        if not v:
            break
        if v["verdict"] == "send_back" and n >= rounds:
            v["verdict"] = "follow_up"
        if v["verdict"] == "accept":
            if handback:   # nothing for Alex: settled done, the reviewer's reason as the caveat
                status, body = "done", f"{body}\n\n**Review:** Settled done: {v.get('reason') or 'nothing in it needs Alex'}.".strip()
            break
        if v["verdict"] == "follow_up":
            status, body = "done", follow_up_body(store, owner, snap, v, body)
            break
        if v["verdict"] != "send_back":   # alex
            if not handback:
                status, body = "needs-alex", f"Review: {v.get('reason') or 'not done'}\n\n{body}"
            break
        n += 1
        message = v["message"] + (HANDBACK_NUDGE if handback else "")
        # The send-back turn's own start line (MTD-hw6kd1); after_review keeps it from splitting attempts.
        store.add_step(tid, key, "start", "Continuing after review", {"after_review": n, "model": model,
                       "cwd": str(cwd)}, turn=turn)
        res2 = stream_claude(store, key, tid, turn, claude_cmd(owner.review_prompt(store, snap, message),
                                                               cfg, model, resume=res["session_id"]),
                             cwd, f"{stem}-review{n}")
        if stopped(store, key):
            return STOPPED
        ok2, status2, body2, error2 = outcome(res2)
        res = merge_turns(res, res2)
        if ok2:
            record_artifacts(store, key, tid, res2, cwd)
        if not (ok2 and status2):
            why = f"failed ({first_line(error2)})" if not ok2 else "ended without a STATUS line"
            status, body = "done", follow_up_body(store, owner, snap, v, first,
                                                  f"It was sent back, but the resumed session {why}.")
            break
        status, body = status2, body2
    return res, status, body, (snap["reviews"] if len(snap["reviews"]) > before else None)


def follow_up_body(store: Store, owner: "Owner", snap: dict, v: dict, body: str, why: str = "") -> str:
    """The result of a run accepted with a review's caveat (review_done): its body, and at the end
    the caveat and the follow-up owner.follow_up filed for what is still missing."""
    kid = owner.follow_up(store, snap, v)
    missing = v.get("message") or ""
    tail = " ".join(x for x in (
        f"Accepted with a caveat: {v.get('reason') or 'not everything is done'}.", why,
        f"Follow-up {kid} filed for Claude: {missing}" if kid else (f"Still to do: {missing}" if missing else "")) if x)
    return f"{body}\n\n**Review:** {tail}".strip()


def record_refusals(store: Store, key: str, tid: str, turn: int, r: dict, refusals: list[dict]) -> None:
    """Store a run's refusals on its record and as one step (inside the state transaction)."""
    if not refusals:
        return
    kept = r.setdefault("refusals", [])
    kept += [{k: v for k, v in x.items() if k != "id"} for x in refusals][:REFUSALS_KEPT - len(kept)]
    r["refusal_count"] = r.get("refusal_count", 0) + len(refusals)
    n = len(refusals)
    store.add_step(tid, key, "error", f"{n} refusal{'s' if n > 1 else ''}: {refusals[0]['summary'][:120]}"
                   + (f" (+{n - 1} more)" if n > 1 else ""), {"refusals": kept[-n:], "error": "refused"}, turn=turn)


# --- streaming: claude's stream-json events -> steps ---------------------------

def short_path(p: str) -> str:
    home = str(Path.home())
    return "~" + p[len(home):] if p.startswith(home + "/") else p


def clip(text: str, n: int) -> str:
    text = str(text)
    return text if len(text) <= n else text[:n].rstrip() + " [...]"


def tool_summary(name: str, inp: dict) -> str:
    """One line for a tool call: `Bash: todo add "x" --parent ab12`, `Edit ~/notes.md`."""
    inp = inp if isinstance(inp, dict) else {}
    if name == "Bash":
        cmd = str(inp.get("command", ""))
        for q in ('"', "'", ""):
            cmd = cmd.replace(f"{q}{TODO}{q}", "todo")
        cmd = cmd.strip()
        first = cmd.splitlines()[0] if cmd else ""
        if (len(cmd) > len(first) or len(first) > 180) and str(inp.get("description", "")).strip():
            return f"$ {first[:60]} ...  ({str(inp['description']).strip()[:140]})"
        return f"$ {first[:180]}{' ...' if len(cmd) > len(first) or len(first) > 180 else ''}"
    if name in ("Read", *WRITE_TOOLS):
        return f"{name} {short_path(str(inp.get('file_path') or inp.get('notebook_path') or ''))}"
    if name in ("Glob", "Grep"):
        where = f" in {short_path(str(inp['path']))}" if inp.get("path") else ""
        return f"{name} {str(inp.get('pattern', ''))[:120]}{where}"
    if name == "WebFetch":
        return f"Fetch {str(inp.get('url', ''))[:180]}"
    if name == "WebSearch":
        return f"Search: {str(inp.get('query', ''))[:160]}"
    if name in ("Task", "Agent"):
        return f"Agent: {str(inp.get('description') or inp.get('prompt', ''))[:160]}"
    if name == "TodoWrite":
        return "Updated its plan"
    for v in inp.values():
        if isinstance(v, str) and v.strip():
            return f"{name}: {v.strip().splitlines()[0][:160]}"
    return name


def result_text(content) -> str:
    if isinstance(content, list):
        return "\n".join(str(c.get("text", "")) for c in content if isinstance(c, dict))
    return str(content or "")


LIVE_EVERY_S = 90.0


class Recorder:
    """Feeds claude's stream-json events into steps of one turn of a run, as they arrive."""

    def __init__(self, store: Store, key: str, tid: str, turn: int):
        self.store, self.key, self.tid, self.turn = store, key, tid, turn
        self.session_id: str | None = None
        self.result: dict = {}
        self.tools: dict[str, int] = {}   # tool_use id -> step id
        self.count = self.dropped = 0
        self.last_text: tuple[int, str] | None = None   # (step id, text) of the newest text step
        self.names: dict[str, tuple[str, dict]] = {}   # tool_use id -> (tool name, input)
        self.refusals: list[dict] = []
        self.errors: dict[str, str] = {}   # tool_use id -> error text (the detail of a later denial)
        self.rate_limit: dict = {}   # the newest rate_limit_event's rate_limit_info
        self.usage = metrics.Usage()   # tokens, context, compactions, subagents: the metrics row
        self._live_at = 0.0            # when live_usd was last written (quota.py reads it)

    def step(self, kind: str, summary: str, data: dict) -> dict | None:
        if self.count >= STEPS_MAX:
            self.dropped += 1
            return None
        self.count += 1
        return self.store.add_step(self.tid, self.key, kind, summary, data, turn=self.turn)

    def feed(self, ev: dict) -> None:
        try:
            self.usage.feed(ev)
        except Exception as e:   # noqa: BLE001  (metrics never cost a step)
            log(f"{self.key}: usage not counted: {type(e).__name__}: {e}")
        t = ev.get("type")
        if t == "assistant":
            self.live_usd()
        sid = ev.get("session_id")
        if sid and not self.session_id:
            self.session_id = sid
            with state_lock(self.store) as box:
                box["state"]["runs"][self.key]["session_id"] = sid
        if t == "result":
            self.result = ev
            self.refusals += result_refusals(ev, {r.get("id") for r in self.refusals}, self.errors)
        elif t == "rate_limit_event":
            self.rate_limit = ev.get("rate_limit_info") or {}
        elif t == "assistant":
            sub = ev.get("parent_tool_use_id")   # set inside a subagent
            for block in (ev.get("message") or {}).get("content") or []:
                if block.get("type") == "text" and block.get("text", "").strip():
                    text = block["text"].strip()
                    st = self.step("text", first_line(text), {"text": clip(text, TEXT_MAX),
                                                             **({"sub": sub} if sub else {})})
                    if st and not sub:
                        self.last_text = (st["id"], text)
                elif block.get("type") == "thinking" and block.get("thinking", "").strip():
                    text = block["thinking"].strip()
                    self.step("thinking", first_line(text), {"text": clip(text, TEXT_MAX),
                                                             **({"sub": sub} if sub else {})})
                elif block.get("type") == "tool_use":
                    name, inp = block.get("name", "?"), block.get("input") or {}
                    data = {"tool": name, "input": clip(json.dumps(inp, ensure_ascii=False), PREVIEW_MAX)}
                    if name in WRITE_TOOLS and isinstance(inp, dict):
                        data["file"] = inp.get("file_path") or inp.get("notebook_path")
                    if sub:
                        data["sub"] = sub
                    st = self.step("tool", tool_summary(name, inp), data)
                    if block.get("id"):
                        self.names[block["id"]] = (name, inp)
                    if st and block.get("id"):
                        self.tools[block["id"]] = st["id"]
        elif t == "user":
            content = (ev.get("message") or {}).get("content")
            for block in content if isinstance(content, list) else []:
                if isinstance(block, dict) and block.get("type") == "tool_result":
                    text = result_text(block.get("content"))
                    if block.get("is_error") or SANDBOX_RE.search(text):
                        if block.get("is_error") and block.get("tool_use_id"):
                            self.errors[block["tool_use_id"]] = text
                        if REFUSAL_RE.search(text):
                            name, inp = self.names.get(block.get("tool_use_id"), ("?", {}))
                            self.refusals.append({"id": block.get("tool_use_id"), "tool": name,
                                                  "summary": tool_summary(name, inp),
                                                  "detail": clip(text.strip(), 300),
                                                  **({"trip": True} if GUARD_TRIP_RE.search(text) else {})})
                    sid_ = self.tools.pop(block.get("tool_use_id"), None)
                    if sid_:
                        self.store.update_step(sid_, {"ok": not block.get("is_error"),
                                                      "output": clip(result_text(block.get("content")).strip(),
                                                                     PREVIEW_MAX)})

    def live_usd(self, force: bool = False) -> None:
        """The run record's `live_usd`: this call's estimated spend so far, at most every LIVE_EVERY_S, so
        quota.sweep sees a long session before it ends. Cleared at the end (the metrics row takes over)."""
        import time
        if not force and time.monotonic() - self._live_at < LIVE_EVERY_S:
            return
        self._live_at = time.monotonic()
        try:
            with state_lock(self.store) as box:
                r = box["state"]["runs"].get(self.key)
                if r is not None:
                    if force:
                        r.pop("live_usd", None)
                    else:
                        r["live_usd"] = round(self.usage.est_usd, 2)
        except Exception as e:   # noqa: BLE001 - an estimate never costs the run
            log(f"{self.key}: live spend not written: {type(e).__name__}: {e}")

    def close(self) -> None:
        if self._live_at:
            self.live_usd(force=True)
        if self.dropped:
            self.count = 0
            self.step("text", f"({self.dropped} more steps not stored)", {"dropped": self.dropped})


def stream_claude(store: Store, key: str, tid: str, turn: int, cmd: list[str], cwd: Path,
                  stem: str, env: dict | None = None) -> dict:
    """Run claude (stream-json), storing steps as they come. Returns {rc, out (the result
    event, or {}), session_id, stderr (path)}. The raw stream is kept in logs/<stem>.jsonl."""
    logs = ddir() / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    errpath = logs / f"{stem}.stderr.log"
    rec = Recorder(store, key, tid, turn)
    started, used_start = metrics.now(), metrics.used7d()
    with open(errpath, "w") as err, open(logs / f"{stem}.jsonl", "w") as raw:
        p = subprocess.Popen(cmd, cwd=cwd, stdout=subprocess.PIPE, stderr=err, text=True,
                             env={**claude_env(), **(env or {})}, bufsize=1)
        for line in p.stdout:
            raw.write(line)
            raw.flush()
            try:
                ev = json.loads(line)
            except ValueError:
                continue
            if isinstance(ev, dict):
                try:
                    rec.feed(ev)
                except Exception as e:   # a step that can't be stored must not lose the run
                    log(f"{key}: step not stored: {type(e).__name__}: {e}")
        rc = p.wait()
    rec.close()
    res = {"rc": rc, "out": rec.result, "session_id": rec.session_id or rec.result.get("session_id"),
           "stderr": errpath, "last_text": rec.last_text, "refusals": rec.refusals,
           "rate_limit": rec.rate_limit, "usage": rec.usage}
    record_call(key, tid, turn, cmd, cwd, stem, res, started, used_start, store)
    res["usd"] = run_usd(res)
    return res


def run_usd(res: dict) -> float | None:
    """What a stream_claude() result (or merge_turns of several) cost on its own: on --resume claude's
    total_cost_usd is the whole session's running total, so this is metrics.record_call's own share
    (MTD-k75sc1), else the reported figure."""
    if res.get("usd") is not None:
        return res["usd"]
    own = getattr(res.get("usage"), "own_usd", None)
    return own if own is not None else (res.get("out") or {}).get("total_cost_usd")


def record_call(key: str, tid: str, turn: int, cmd: list[str], cwd: Path, stem: str, res: dict,
                started: str, used_start: float | None, store: Store | None = None) -> None:
    """The session's row in metrics.db (metrics.py): what it cost and how it went. Never raises."""
    try:
        info = metrics.parse_stem(stem)
        job = key[4:].split("@", 1)[0] if key.startswith("job:") else None
        kind = ("job-" if job else "") + info["kind"].removeprefix("job-")
        ok, status, _, error = outcome(res)
        model = cmd[cmd.index("--model") + 1] if "--model" in cmd else None
        pick = None   # dispatch's per-task model choice (taskmodel.py, todo 6fn9): who picked it and why
        try:
            pick = ((store.runs(task=tid).get(key) if store and tid else None) or {}).get("model_pick")
        except Exception:   # noqa: BLE001
            pass
        metrics.record_call(
            kind, res["usage"], started=started, rc=res["rc"], ok=ok, key=key, task=tid,
            job=job, turn=turn, attempt=info["attempt"], cwd=cwd, model=model,
            resumed="--resume" in cmd, status=status, error=error, prompt=cmd[cmd.index("-p") + 1],
            stem=stem, used_start=used_start, compact_window=compact_window() or None,
            extra={"model_by": pick.get("by"), "model_why": pick.get("why")} if pick else None)
    except Exception as e:   # noqa: BLE001
        log(f"{key}: metrics not recorded: {type(e).__name__}: {e}")


def outcome(res: dict) -> tuple[bool, str | None, str, str | None]:
    """(ok, status, body, error) from a finished stream_claude()."""
    out, errpath = res["out"], res["stderr"]
    text = str(out.get("result") or "").strip()
    ok = res["rc"] == 0 and bool(out) and not out.get("is_error", True) and bool(text)
    if "Background tasks still running" in errpath.read_text():
        ok = False   # it ended with subagents still working; the job is half done
    status, body = parse_result(text) if ok else (None, text)
    # ok with status None: no status line. The caller resumes the session once to ask for it
    # (ask_status), then hands it to Owner.no_status.
    error = None if ok else (out.get("subtype") or errpath.read_text().strip()[-300:] or f"exit {res['rc']}")
    return ok, status, body, error


def record_artifacts(store: Store, key: str, tid: str, res: dict, cwd: Path) -> None:
    """Store the ARTIFACT lines of a session's final message (a failure here never fails the run)."""
    try:
        artifacts.record(store, tid, key, str((res.get("out") or {}).get("result") or ""), cwd)
    except Exception as e:   # noqa: BLE001
        log(f"{key}: artifacts not recorded: {e}")


def result_step(store: Store, key: str, tid: str, turn: int, res: dict, status: str | None,
                body: str, error: str | None) -> None:
    out = res["out"]
    data = {"status": status or "failed", "text": clip(body, TEXT_MAX), "error": error,
            "cost_usd": run_usd(res), "duration_ms": out.get("duration_ms"),
            "turns": out.get("num_turns")}
    u = res.get("usage")
    if u is not None:   # how big the session got (metrics.py has the rest)
        data.update(peak_context=u.peak or None, compactions=len(u.compactions), subagents=len(u.subs))
    if error:
        store.add_step(tid, key, "error", f"Failed: {first_line(error)}", data, turn=turn)
        return
    last = res.get("last_text")
    if last and parse_result(last[1])[1] == parse_result(str(out.get("result") or ""))[1]:
        store.update_step(last[0], {"final": True})   # the same words as the result: the UI shows one
    store.add_step(tid, key, "result", first_line(body), data, turn=turn)


def deliver(store: Store, key: str, note: tuple | None, send=notify) -> None:
    """Send a (message, title) notification and record whether it failed on the run. Called
    after the state transaction, so a slow phone notification never holds the database."""
    if not note:
        return
    err = send(note[0], note[1], **(note[2] if len(note) > 2 else {}))   # note[2]: tag/url/actions
    with state_lock(store) as box:
        box["state"]["runs"][key]["notify_error"] = err


# --- the run ---------------------------------------------------------------------

def run(key: str, owner: Owner, cfg: dict, store: Store) -> int:
    """Runs inside the transient unit: one claude -p for run `key`, its outcome given to `owner`."""
    with state_lock(store) as box:
        r = box["state"]["runs"].get(key)
        if r is None:   # the dispatcher's launch fault (chat 6dbs): it treats a death before claude as its own
            raise SystemExit(f"LaunchFault: run {key} is not in this runner's state store ({store.db_path}); "
                             f"is it importing another copy of magictodo ({Path(__file__).parent})?")
        tid, attempts, cwd = r["task"], r["attempts"], Path(r["cwd"])
    try:
        resume = r.get("resumed_from")   # a relaunch after a cut-off continues that session (dispatch.py)
        fork = None if resume else owner.fork_from(store, r)   # a chat about a job: a copy of its session
        r = {**r, "fork_from": fork}   # prepare renders the turn for it
        prompt, model = owner.prepare(store, r, cfg)
        cfg = {**cfg, "effort": owner.effort(store, r, cfg)}
    except Gone as e:
        with state_lock(store) as box:
            box["state"]["runs"][key].update(status="failed", error=str(e))
        return 1
    stem = f"{key.replace(':', '').replace('@', '_')}-{attempts}"
    logs = ddir() / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    base, n = stem, 1
    while (logs / f"{stem}.prompt.md").exists():   # a rerun that used no attempt (reboot, usage limit)
        n += 1                                       # writes beside the earlier run's logs, not over them
        stem = f"{base}~{n}"                         # (metrics.parse_stem drops the ~n)
    (logs / f"{stem}.prompt.md").write_text(prompt)
    why = taskmodel.shown_why(r.get("model_pick"))   # dispatch's per-task model choice (todo 6fn9)
    store.add_step(tid, key, "start", f"Started{f' (attempt {attempts})' if attempts > 1 else ''}"
                   f"{f' on {model}' if model else ''}{f' ({why})' if why else ''}",
                   {"attempt": attempts, "model": model, "cwd": str(cwd), **({"model_why": why} if why else {})})
    if resume:
        store.add_step(tid, key, "text", f"Resuming the earlier session {resume[:8]} instead of starting over",
                       {"resumed_from": resume})
    mark_claude_started(store, key)
    res = stream_claude(store, key, tid, 0, claude_cmd(prompt, cfg, model, resume=resume or fork, fork=bool(fork)),
                        cwd, stem, owner.env(store, r))
    if stopped(store, key):
        return 0   # Alex pressed Stop: stop() records it; nothing here may say "failed"
    ok, status, body, error = outcome(res)
    chat = ok and owner.is_chat(store, r)
    if chat:
        status = "chat"   # whatever it ended with: the task stays open
    if ok:
        record_artifacts(store, key, tid, res, cwd)
    if ok and status is None and res["session_id"]:
        res, status, body = ask_status(store, key, owner, cfg, model, res, body, tid, 0, cwd, stem)
        if stopped(store, key):
            return 0
    reviewed = review_done(store, key, owner, cfg, model, res, status, body, tid, 0, cwd, stem, ok and not chat)
    if reviewed is STOPPED:
        return 0
    res, status, body, reviews = reviewed
    out = res["out"]
    meta = {"finished": dt.datetime.now().isoformat(timespec="seconds"), "exit": res["rc"],
            "session_id": res["session_id"] or resume, "api_equiv_usd": run_usd(res),
            "model": model, "effort": cfg["effort"], "turn_s": (out.get("duration_ms") or 0) / 1000}
    quota = None if ok else quota_until(res)
    if quota:
        error = f"Claude's usage limit is reached until {quota}"
    # no status line, even when asked: shown like needs-alex (the owner decides what it means)
    result_step(store, key, tid, 0, res, "done" if chat else status or ("needs-alex" if ok else None), body, error)

    if quota:   # blocked, no attempt used: it starts again after the reset
        with state_lock(store) as box:
            rr = box["state"]["runs"][key]
            record_refusals(store, key, tid, 0, rr, res["refusals"])
            rr.update(status="blocked", blocked=f"quota (until {quota})", quota_until=quota, error=error, **meta)
        log(f"{key}: BLOCKED on the usage limit until {quota}")
        return 1

    if not ok:
        with state_lock(store) as box:
            rr = box["state"]["runs"][key]
            record_refusals(store, key, tid, 0, rr, res["refusals"])
            rr.update(status="failed", error=error, **meta)
            if resume and (not res["session_id"] or NO_SESSION_RE.search(res["stderr"].read_text())):
                rr["resume_failed"] = True   # the session can't be loaded: the next attempt starts fresh
                rr["session_id"] = None
            last = rr["attempts"] >= cfg["max_attempts"]
        log(f"{key}: FAILED ({error}); attempt {attempts} of {cfg['max_attempts']}")
        if last:
            with state_lock(store) as box:
                rr = box["state"]["runs"][key]
                note = owner.hand_back(store, rr, f"Claude failed {attempts} times (last: {error}). "
                                       f"Logs: {logs}/{stem}.*")
            deliver(store, key, note, owner.notify)
        return 1

    with state_lock(store) as box:
        rr = box["state"]["runs"][key]
        record_refusals(store, key, tid, 0, rr, res["refusals"])
        if reviews is not None:
            rr["reviews"] = reviews[-REVIEWS_KEPT:]
        rr.update(status="finishing", result=body[:2000], **meta)
        if status == "done" and res["refusals"]:
            rr["warning"] = f"done, but {len(res['refusals'])} tool call(s) were refused"
        note = owner.settle(store, rr, status, body) if status else owner.no_status(store, rr, body)
    deliver(store, key, note, owner.notify)
    log(f"{key}: {status or 'no STATUS line'}: {'(incognito)' if rr.get('incognito') else first_line(body)}")
    billing.after_run(store, cwd)   # a scratch folder gets its billing project (never raises)
    projstate.after_run(store, rr, status, key)   # the project's State doc, when it has new commits (never raises)
    return 0


# --- replies: Alex answers a run; claude --resume continues the same session ----

def queued_reply(r: dict) -> dict | None:
    return next((x for x in r.get("replies", []) if x["status"] == "queued"), None)


def latest_run(runs: dict, tid: str) -> tuple[str, dict] | None:
    """The task's most recent run that has a session to continue."""
    mine = [(k, r) for k, r in runs.items() if r["task"] == tid and r.get("session_id")]
    return mine[-1] if mine else None


def cycle_key(task: dict) -> str:
    """The run key of the task's current cycle (dispatch.cycle_key)."""
    return f"{task['id']}@{task['completed'] or 'new'}"


def take_early(state: dict, key: str, prev: dict | None) -> list[dict]:
    """The replies a new run record for `key` starts with (dispatch, inside the state lock): the
    ones still queued on the record it replaces, then those sent before any run existed
    (`state["early"]`, queue_reply's `early`), which leave the state (emptied, not removed: a
    removed key would not be written back)."""
    early = state.get("early") or {}
    return [x for x in (prev or {}).get("replies", []) if x["status"] == "queued"] + early.pop(key, [])


QUOTE_MAX = 4000   # as chat.QUOTE_MAX


def reply_text(rep: dict) -> str:
    """What a reply says to Claude: the passage Alex quoted with it (the app's "Chat about this" on selected
    text, `todo reply --quote`; docs/design-panes.md F10), then his words."""
    q = (rep.get("quote") or "").strip()
    if not q:
        return rep["text"]
    return "Alex quoted this passage:\n\n" + "\n".join("> " + ln for ln in q.splitlines()) + "\n\n" + rep["text"]


def queue_reply(store: Store, tid: str, text: str, files: list[int] | None = None,
                op: str | None = None, early: dict | None = None,
                quote: str | None = None) -> tuple[str, dict, dict]:
    """Queue Alex's reply on the task's latest run (the poller starts it when a slot is free
    and the run isn't going). `files`: attachment ids sent with it (a chat's, chat.check_files).
    `op`: the app's outbox id for it (X-Todo-Op), kept on the step so the app can tell its
    queued copy has arrived (todo mbag). `early`: the task, when it may take a message before its
    first turn has a session (a chat, todo szs8): it is queued on the current cycle's run (made, but
    no session yet) or, before the dispatcher has made one, in `state["early"]` under that run's key;
    the new run takes it over (take_early) and the poller answers it once the first turn has ended.
    `quote`: a passage Alex quoted with it (kept on the reply and its step; reply_text puts it in the prompt).
    Returns (run key, reply, its `message` step)."""
    text = text.strip()
    quote = (quote or "").strip()[:QUOTE_MAX] or None
    if not text:
        raise TodoError("the reply is empty")
    with state_lock(store) as box:
        found = latest_run(box["state"]["runs"], tid)
        if found:
            key, r = found
            replies = r.setdefault("replies", [])
        elif early is not None:
            key = cycle_key(early)
            r = box["state"]["runs"].get(key)
            replies = (r.setdefault("replies", []) if r is not None
                       else box["state"].setdefault("early", {}).setdefault(key, []))
        else:
            raise TodoError("no Claude session to reply to: assign the task to Claude first")
        reply = {"id": secrets.token_hex(4), "text": text,
                 "time": dt.datetime.now().isoformat(timespec="seconds"), "status": "queued",
                 **({"files": files} if files else {}), **({"quote": quote} if quote else {})}
        replies.append(reply)
        step = store.add_step(tid, key, "message", first_line(text), {"from": "alex", "text": text,
                              "reply": reply["id"], **({"files": files} if files else {}),
                              **({"quote": quote} if quote else {}),
                              **({"op": op} if op else {})}, turn=len(replies))
    store.poke()
    return key, reply, step


def end_reply(store: Store, key: str, r: dict, status: str, error: str | None = None) -> None:
    """Close the running reply on run record r (inside the state transaction). A failed one
    puts the run back in the state it was in before."""
    rep = next((x for x in r.get("replies", []) if x["id"] == r.get("reply_running")), None)
    if rep:
        rep.update(status=status, finished=dt.datetime.now().isoformat(timespec="seconds"),
                   **({"error": error} if error else {}))
    r.pop("reply_running", None)
    before = r.pop("status_before_reply", None)
    if status == "failed":
        r["status"] = before or "done"
        turn = r.get("replies", []).index(rep) + 1 if rep else 0
        store.add_step(r["task"], key, "error", f"Reply not answered: {first_line(error or '?')}",
                       {"error": error, "reply": rep and rep["id"]}, turn=turn)


def reply_failed(store: Store, key: str, error: str) -> None:
    with state_lock(store) as box:
        end_reply(store, key, box["state"]["runs"][key], "failed", error)


def run_reply(key: str, owner: Owner, cfg: dict, store: Store) -> int:
    """Runs inside the transient unit: Alex's queued reply, as claude -p --resume."""
    with state_lock(store) as box:
        r = box["state"]["runs"][key]
        rep = next(x for x in r["replies"] if x["id"] == r["reply_running"])
        tid, cwd, session = r["task"], Path(r["cwd"]), r["session_id"]
        turn = r["replies"].index(rep) + 1
        cfg = {**cfg, "effort": r.get("effort")}
    model = owner.reply_model(store, r)   # a model: tag set since (the app, a chat escalating itself) wins
    if model != r.get("model"):
        with state_lock(store) as box:
            box["state"]["runs"][key]["model"] = model
            if box["state"]["runs"][key].get("model_pick"):
                box["state"]["runs"][key]["model_pick"] = {"model": model, "by": "tag", "why": "the task's model: tag"}
    prompt, title = owner.reply_prompt(store, r, rep)
    stem = f"{key.replace(':', '').replace('@', '_')}-reply{turn}"
    store.add_step(tid, key, "start", "Continuing with your reply", {"reply": rep["id"], "model": model,
                   "cwd": str(cwd)}, turn=turn)
    res = stream_claude(store, key, tid, turn, claude_cmd(prompt, cfg, model, resume=session), cwd, stem,
                        owner.env(store, r, rep))
    if stopped(store, key):
        return 0
    ok, status, body, error = outcome(res)
    chat = ok and owner.is_chat(store, r)
    if chat:
        status = "chat"
    if ok:
        record_artifacts(store, key, tid, res, cwd)
    if ok and status is None and res["session_id"]:
        res, status, body = ask_status(store, key, owner, cfg, model, res, body, tid, turn, cwd, stem)
        if stopped(store, key):
            return 0
    reviewed = review_done(store, key, owner, cfg, model, res, status, body, tid, turn, cwd, stem, ok and not chat)
    if reviewed is STOPPED:
        return 0
    res, status, body, reviews = reviewed
    out = res["out"]
    if not ok:
        reply_failed(store, key, error)
        log(f"{key}: reply FAILED ({error})")
        deliver(store, key, (f"Claude couldn't answer your reply: {first_line(error)}",
                             f"Claude: {title}"), owner.notify)
        return 1
    result_step(store, key, tid, turn, res, "done" if chat else status or "needs-alex", body, None)
    with state_lock(store) as box:
        rr = box["state"]["runs"][key]
        record_refusals(store, key, tid, turn, rr, res["refusals"])
        if reviews is not None:
            rr["reviews"] = reviews[-REVIEWS_KEPT:]
        end_reply(store, key, rr, "done")
        rr.update(status="finishing", result=body[:2000],
                  finished=dt.datetime.now().isoformat(timespec="seconds"),
                  turn_s=(out.get("duration_ms") or 0) / 1000,
                  session_id=res["session_id"] or session,
                  api_equiv_usd=(rr.get("api_equiv_usd") or 0) + (run_usd(res) or 0))
        note = owner.settle(store, rr, status, body) if status else owner.no_status(store, rr, body)
    deliver(store, key, note, owner.notify)
    log(f"{key}: reply {status or 'no STATUS line'}: {'(incognito)' if rr.get('incognito') else first_line(body)}")
    billing.after_run(store, cwd)
    projstate.after_run(store, rr, status, key)
    return 0


# --- Stop: Alex stops a running run (or reply) from the app ---------------------

def stopped(store: Store, key: str) -> bool:
    """Whether Alex pressed Stop on this run (the runner then writes nothing)."""
    return bool(store.runs().get(key, {}).get("stopping"))


def stop(store: Store, tid: str, owner: Owner) -> tuple[str, dict]:
    """Stop the task's running Claude run or reply. Returns (run key, outcome) where outcome
    is "stopped", or "finished" when it ended on its own before Stop took effect.

    A run: it is recorded `stopped` (never retried; not failed, not interrupted), a
    "Stopped by you" step is added, and owner.taken_back() takes the work back from Claude, with
    the session kept, so the reply box continues it. A reply: that reply is marked stopped and
    the run goes back to the state it was in before the reply; the owner is not told.
    Either way, replies still queued for the run are discarded (status `stopped`)."""
    with state_lock(store) as box:
        runs = box["state"]["runs"]
        mine = [(k, r) for k, r in runs.items() if r["task"] == tid and r["status"] == "running"]
        if not mine:
            raise TodoError("nothing of this task's is running")
        key, r = mine[-1]
        r["stopping"] = dt.datetime.now().isoformat(timespec="seconds")
        unit = r.get("unit") or owner.unit(key)
    try:
        owner.stop_unit(unit)
    except subprocess.TimeoutExpired:
        log(f"{key}: systemctl stop {unit} timed out")
    with state_lock(store) as box:
        r = box["state"]["runs"][key]
        now = dt.datetime.now().isoformat(timespec="seconds")
        if r["status"] != "running":   # it finished (done, handed back) as Stop came in
            r.pop("stopping", None)
            return key, "finished"
        rep = next((x for x in r.get("replies", []) if x["id"] == r.get("reply_running")), None)
        r.pop("stopping", None)
        # Replies still queued behind this run are dropped (marked stopped, with a step in the
        # feed); a reply Alex sends after Stop is queued afresh and works as usual.
        for q in [x for x in r.get("replies", []) if x["status"] == "queued"]:
            q.update(status="stopped", finished=now)
            store.add_step(tid, key, "error", "Queued reply dropped by Stop",
                           {"stopped": True, "reply": q["id"]}, turn=r["replies"].index(q) + 1)
        if rep:
            rep.update(status="stopped", finished=now)
            r.pop("reply_running", None)
            r["status"] = r.pop("status_before_reply", None) or "done"
            turn = r["replies"].index(rep) + 1
            store.add_step(tid, key, "error", "Stopped by you", {"stopped": True, "reply": rep["id"]}, turn=turn)
            log(f"{key}: reply stopped by Alex")
            return key, "stopped"
        r.update(status="stopped", finished=now, stopped=now, handed_back_seq=r.get("seq"))
        store.add_step(tid, key, "error", "Stopped by you", {"stopped": True})
        owner.taken_back(store, r)
    log(f"{key}: stopped by Alex")
    return key, "stopped"
