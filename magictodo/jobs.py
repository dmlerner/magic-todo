"""The jobs registry: standing unattended Claude work (docs/claude-automations-design.md).

A job is a row in the `jobs` table, written only through these functions (the `todo job`
commands call them). A run of a job is a row of the `runs` table with `job` set; an external
job (its own command starts Claude or only reports, run by its generated timer or its own caller)
records each run with `report`.
This is the table, the CLI's functions and `busy`; health is jobhealth.py, the runner
(`todo job run`) jobrun.py, triggers jobtrig.py (mail, retries) and jobtimer.py (schedules as
generated systemd timers).
"""

from __future__ import annotations

import datetime as dt
import json
import os
import re
import subprocess
from pathlib import Path

from .model import TodoError, now_stamp
from .store import Store, save_run

NAME_RE = re.compile(r"[a-z0-9][a-z0-9._-]{0,47}")
DURATION_RE = re.compile(r"\d+[mhdw]")
KINDS = ("managed", "external")
OUTCOMES = ("done", "nothing", "blocked", "failed")
GOOD = ("done", "nothing")   # outcomes that count as a good run for `expect_every`
MAX_SUMMARY = 2000

# Columns that hold a JSON list / object, and the plain ones. `set` and `add` use these.
LISTS = ("uses", "writes", "sites")
PLAIN = ("purpose", "cwd", "tickets", "kind", "prompt_file", "model", "deny", "max_runtime",
         "budget_usd", "max_per_day", "expect_every", "ends")
TRIGGERS = ("mail", "every", "at")
SANDBOX_MODES = ("on", "off")   # extra["sandbox"]; see magictodo/sandbox.py


def _loads(v, default):
    try:
        return json.loads(v) if v else default
    except ValueError:
        return default


def view(row) -> dict:
    """A jobs row as a dict with the JSON columns decoded."""
    j = dict(row)
    for k in LISTS:
        j[k] = _loads(j[k], [])
    j["triggers"] = _loads(j["triggers"], {})
    j["paused"] = _loads(j["paused"], None)
    j["extra"] = _loads(j["extra"], {})
    return j


def state(j: dict, today: dt.date | None = None) -> str:
    """The coarse state `todo job list` shows. The full health states (running, failing,
    stale, ...) come from the poller (MTD-cdah40)."""
    today = today or dt.date.today()
    if j["retired"]:
        return "retired"
    if j["ends"] and j["ends"][:10] < today.isoformat():
        return "ended"
    if j["paused"]:
        return "tripped" if (j["paused"] or {}).get("by") == "tripwire" else "paused"
    return "active"


def _csv(v) -> list[str]:
    if isinstance(v, str):
        return [x.strip() for x in v.split(",") if x.strip()]
    return [str(x).strip() for x in v or [] if str(x).strip()]


def _check_duration(field: str, v: str | None) -> str | None:
    if v is None or v == "":
        return None
    if not DURATION_RE.fullmatch(v):
        raise TodoError(f"{field}: {v!r} is not a duration like 30m, 2h, 1d, 2w")
    return v


def _check_date(field: str, v: str | None) -> str | None:
    if v is None or v == "":
        return None
    try:
        dt.datetime.strptime(v, "%Y-%m-%dT%H:%M" if "T" in v else "%Y-%m-%d")
    except ValueError:
        raise TodoError(f"{field}: {v!r} is not YYYY-MM-DD[THH:MM]") from None
    return v


def _check_triggers(trig: dict) -> None:
    if trig.get("every"):
        _check_duration("every", trig["every"])
        from .jobtimer import every_calendar
        every_calendar(trig["every"])   # raises when systemd cannot express it
    if trig.get("at"):
        from .jobtimer import check_calendar
        check_calendar(trig["at"])


def _clean(fields: dict) -> dict:
    """Validate and normalise changed fields; returns column values (lists/triggers as JSON)."""
    out: dict = {}
    for k, v in fields.items():
        if k in LISTS:
            out[k] = json.dumps(_csv(v), ensure_ascii=False)
        elif k == "kind":
            if v not in KINDS:
                raise TodoError(f"kind must be one of {', '.join(KINDS)}")
            out[k] = v
        elif k in ("max_runtime", "expect_every"):
            out[k] = _check_duration(k, v)
            if k == "max_runtime" and out[k] is None:
                raise TodoError("max_runtime cannot be empty")
        elif k == "ends":
            out[k] = _check_date(k, v)
        elif k == "cwd":
            out[k] = str(Path(os.path.expanduser(v)).resolve()) if v else None
            if not out[k]:
                raise TodoError("cwd cannot be empty")
        elif k == "tickets" or k == "prompt_file":
            out[k] = str(Path(os.path.expanduser(v)).resolve()) if v else None
        elif k == "budget_usd":
            try:
                out[k] = float(v) if v not in (None, "") else None
            except ValueError:
                raise TodoError(f"budget_usd: {v!r} is not a number") from None
        elif k == "max_per_day":
            try:
                out[k] = int(v)
            except (TypeError, ValueError):
                raise TodoError(f"max_per_day: {v!r} is not a whole number") from None
            if out[k] < 1:
                raise TodoError("max_per_day must be at least 1")
        elif k in PLAIN:
            out[k] = v if v not in ("",) else None
        else:
            raise TodoError(f"unknown job field {k!r}")
    return out


def _get(conn, name: str) -> dict:
    row = conn.execute("SELECT * FROM jobs WHERE name = ?", (name,)).fetchone()
    if row is None:
        names = [r[0] for r in conn.execute("SELECT name FROM jobs WHERE retired IS NULL ORDER BY name")]
        raise TodoError(f"no job named {name!r}" + (f" (jobs: {', '.join(names)})" if names else ""))
    return view(row)


def get(store: Store, name: str) -> dict:
    with store._reader() as conn:
        return _get(conn, name)


def listing(store: Store, include_retired: bool = False) -> list[dict]:
    with store._reader() as conn:
        rows = conn.execute("SELECT * FROM jobs ORDER BY name").fetchall()
    out = [view(r) for r in rows]
    return out if include_retired else [j for j in out if not j["retired"]]


def _check_sandbox(v: str) -> str:
    if v not in SANDBOX_MODES:
        raise TodoError(f"sandbox must be one of {', '.join(SANDBOX_MODES)}")
    return v


def add(store: Store, name: str, *, cwd: str, purpose: str = "", triggers: dict | None = None,
        command: str | None = None, sandbox: str | None = None, sandbox_exception: str | None = None,
        **fields) -> dict:
    """Register a job. `command`: what an external job's generated timer runs (wrapped in
    `todo-job wrap NAME --`, through /bin/sh in its cwd). `sandbox_exception`: why the job stays
    unsandboxed by design (docs/sandbox.md "Exceptions"), shown where its sandbox state is."""
    if not NAME_RE.fullmatch(name or ""):
        raise TodoError(f"job name {name!r}: use lower-case letters, digits, '.', '_' or '-' (at most 48)")
    if not purpose.strip():
        raise TodoError("a job needs --purpose (one sentence: what it is for)")
    cols = _clean({"cwd": cwd, "purpose": purpose.strip(), **{k: v for k, v in fields.items() if v is not None}})
    if not Path(cols["cwd"]).is_dir():
        raise TodoError(f"cwd {cols['cwd']} is not a folder")
    if cols.get("prompt_file") and not Path(cols["prompt_file"]).is_file():
        raise TodoError(f"prompt file {cols['prompt_file']} does not exist")
    trig = {k: v for k, v in (triggers or {}).items() if v}
    unknown = set(trig) - set(TRIGGERS)
    if unknown:
        raise TodoError(f"unknown trigger {sorted(unknown)[0]!r}")
    _check_triggers(trig)
    created = now_stamp()
    extra = {}
    if trig.get("mail"):
        extra["mail_since"] = created   # the mail trigger's baseline: mail before it is never replayed
    if command:
        extra["command"] = command
    if sandbox and _check_sandbox(sandbox) == "on":
        extra["sandbox"] = "on"
    if sandbox_exception and sandbox_exception.strip():
        extra["sandbox_exception"] = sandbox_exception.strip()
    cols.update(name=name, created=created, triggers=json.dumps(trig, ensure_ascii=False),
                extra=json.dumps(extra, ensure_ascii=False))
    with store.write() as conn:
        if conn.execute("SELECT 1 FROM jobs WHERE name = ?", (name,)).fetchone():
            raise TodoError(f"job {name!r} already exists (`todo job set`; a retired one: `todo job resume`)")
        keys = list(cols)
        conn.execute(f"INSERT INTO jobs ({', '.join(keys)}) VALUES ({', '.join('?' * len(keys))})",
                     [cols[k] for k in keys])
        store.touch_export()
        return _get(conn, name)


def set_fields(store: Store, name: str, fields: dict, triggers: dict | None = None,
               command: str | None = None, sandbox: str | None = None,
               sandbox_exception: str | None = None) -> dict:
    """Change fields (None = leave; "" clears where clearing makes sense). `triggers` merges
    into the job's triggers, an empty value removing that trigger. `command` ("" clears) is an
    external job's scheduled command; `sandbox_exception` ("" clears) why it stays unsandboxed. A mail trigger that is new gets a fresh baseline (now)."""
    cols = _clean({k: v for k, v in fields.items() if v is not None})
    with store.write() as conn:
        job = _get(conn, name)
        extra = dict(job["extra"])
        if triggers:
            trig = dict(job["triggers"])
            for k, v in triggers.items():
                if k not in TRIGGERS:
                    raise TodoError(f"unknown trigger {k!r}")
                if v:
                    trig[k] = v
                else:
                    trig.pop(k, None)
            _check_triggers(trig)
            if trig.get("mail") and not job["triggers"].get("mail"):
                extra["mail_since"] = now_stamp()
            cols["triggers"] = json.dumps(trig, ensure_ascii=False)
        if command is not None:
            if command:
                extra["command"] = command
            else:
                extra.pop("command", None)
        if sandbox is not None:   # phase 4 (magictodo/sandbox.py): on, or off (the default)
            if _check_sandbox(sandbox) == "on":
                extra["sandbox"] = "on"
            else:
                extra.pop("sandbox", None)
        if sandbox_exception is not None:   # MTD-df5b9v: a documented reason to stay off
            if sandbox_exception.strip():
                extra["sandbox_exception"] = sandbox_exception.strip()
            else:
                extra.pop("sandbox_exception", None)
        if extra != job["extra"]:
            cols["extra"] = json.dumps(extra, ensure_ascii=False)
        if cols.get("cwd") and not Path(cols["cwd"]).is_dir():
            raise TodoError(f"cwd {cols['cwd']} is not a folder")
        if cols.get("prompt_file") and not Path(cols["prompt_file"]).is_file():
            raise TodoError(f"prompt file {cols['prompt_file']} does not exist")
        if cols:
            conn.execute(f"UPDATE jobs SET {', '.join(k + ' = ?' for k in cols)} WHERE name = ?",
                         [*cols.values(), name])
            store.touch_export()
        return _get(conn, name)


def pause(store: Store, name: str | None, by: str = "alex", all_: bool = False, reason: str = "") -> list[str]:
    """`by` is who paused it: alex, or tripwire (a guard tripped it; `state` shows `tripped`)."""
    with store.write() as conn:
        names = ([r[0] for r in conn.execute("SELECT name FROM jobs WHERE retired IS NULL AND paused IS NULL")]
                 if all_ else [_get(conn, name)["name"]])
        stamp = json.dumps({"time": now_stamp(), "by": by, **({"reason": reason[:300]} if reason else {})})
        for n in names:
            conn.execute("UPDATE jobs SET paused = COALESCE(paused, ?) WHERE name = ?", (stamp, n))
        if names:
            store.touch_export()
    return names


def resume(store: Store, name: str | None, all_: bool = False) -> list[str]:
    """Clear `paused` (and `retired`: resuming a retired job brings it back)."""
    with store.write() as conn:
        names = ([r[0] for r in conn.execute("SELECT name FROM jobs WHERE paused IS NOT NULL")]
                 if all_ else [_get(conn, name)["name"]])
        for n in names:
            conn.execute("UPDATE jobs SET paused = NULL, retired = CASE WHEN ? THEN NULL ELSE retired END "
                         "WHERE name = ?", (0 if all_ else 1, n))
        if names:
            store.touch_export()
    return names


def retire(store: Store, name: str) -> dict:
    """Take the job out of every list and poll. The row, its runs and its history stay."""
    with store.write() as conn:
        _get(conn, name)
        conn.execute("UPDATE jobs SET retired = COALESCE(retired, ?) WHERE name = ?", (now_stamp(), name))
        store.touch_export()
        return _get(conn, name)


def report(store: Store, name: str, outcome: str, summary: str = "", reason: str = "") -> dict:
    """Record one run of an (external) job: a runs row with `job` set, and the job's last_* fields."""
    if outcome not in OUTCOMES:
        raise TodoError(f"outcome must be one of {', '.join(OUTCOMES)}")
    now = now_stamp()
    summary = summary.strip()[:MAX_SUMMARY]
    with store.write() as conn:
        job = _get(conn, name)
        n = conn.execute("SELECT count(*) FROM runs WHERE job = ?", (name,)).fetchone()[0]
        key = f"job:{name}@{now}"
        while conn.execute("SELECT 1 FROM runs WHERE key = ?", (key,)).fetchone():
            n += 1
            key = f"job:{name}@{now}#{n}"
        # `starts` stays empty on purpose: dispatch counts starts against its own daily cap.
        rec = {"task": "", "job": name, "title": name, "status": outcome, "outcome": outcome,
               "summary": summary, "attempts": 1, "starts": [], "at": now, "finished": now,
               "cwd": job["cwd"], "external": True, **({"reason": reason} if reason else {})}
        save_run(conn, key, rec)
        sets = "last_run = ?, last_outcome = ?, last_summary = ?"
        args = [now, outcome, summary]
        if outcome in GOOD:
            sets += ", last_good = ?"
            args.append(now)
        conn.execute(f"UPDATE jobs SET {sets} WHERE name = ?", [*args, name])
        store.touch_export()
        return {"key": key, **_get(conn, name)}


def note_run(store: Store, name: str, outcome: str, summary: str = "", at: str | None = None,
             good: bool = False) -> None:
    """The runner (jobrun.py) records a finished run on the job row; `good` also sets last_good
    and clears the runner's `failing` flag (a good run proves the job works again)."""
    at = at or now_stamp()
    with store.write() as conn:
        conn.execute("UPDATE jobs SET last_run = ?, last_outcome = ?, last_summary = ?"
                     + (", last_good = ?, extra = json_remove(extra, '$.failing')" if good else "") + " WHERE name = ?",
                     [at, outcome, summary.strip()[:MAX_SUMMARY], *([at] if good else []), name])
        store.touch_export()


def flag_failing(store: Store, name: str, why: str) -> None:
    """The runner's flag: the job is `failing` at once (health pushes once), e.g. a run that
    ended without a status line even when asked (rerunning it could send the same mail twice).
    A good run or Retry clears it."""
    with store.write() as conn:
        conn.execute("UPDATE jobs SET extra = json_set(extra, '$.failing', json(?)) WHERE name = ?",
                     (json.dumps({"time": now_stamp(), "why": why[:300]}), name))
        store.touch_export()


def replace_due(store: Store, name: str, due: list[tuple[str, str]]) -> None:
    """A run's DUE: lines replace the job's pending follow-ups (none: it has none)."""
    now = now_stamp()
    with store.write() as conn:
        conn.execute("DELETE FROM job_due WHERE job = ?", (name,))
        conn.executemany("INSERT INTO job_due (job, due, text, created) VALUES (?, ?, ?, ?)",
                         [(name, d, t, now) for d, t in due])
        store.touch_export()


def add_due(store: Store, name: str, due: str, text: str) -> list[tuple[str, str]]:
    """`todo job due NAME DATE "text"`: add one follow-up (one with the same text is replaced, so
    rescheduling is the same command). Returns the job's follow-ups."""
    _check_date("due", due)
    text = " ".join(text.split())
    if not text:
        raise TodoError("a follow-up needs text: what to do then")
    now = now_stamp()
    with store.write() as conn:
        _get(conn, name)
        conn.execute("DELETE FROM job_due WHERE job = ? AND text = ?", (name, text))
        conn.execute("INSERT INTO job_due (job, due, text, created) VALUES (?, ?, ?, ?)", (name, due, text, now))
        store.touch_export()
    return pending_due(store, name)


def pending_due(store: Store, name: str) -> list[tuple[str, str]]:
    with store._reader() as conn:
        return [(r[0], r[1]) for r in conn.execute("SELECT due, text FROM job_due WHERE job = ? ORDER BY due, id", (name,))]


def check(store: Store, name: str) -> dict:
    """The heartbeat: "looked, nothing to do". Counts as a good check-in for `expect_every`."""
    now = now_stamp()
    with store.write() as conn:
        _get(conn, name)
        conn.execute("UPDATE jobs SET last_check = ?, last_good = ? WHERE name = ?", (now, now, name))
        store.touch_export()
        return _get(conn, name)


def runs(store: Store, name: str, limit: int = 10) -> list[dict]:
    """The job's newest runs (reports and, later, runner runs), newest first."""
    with store._reader() as conn:
        rows = conn.execute("SELECT key, status, started, finished, body FROM runs WHERE job = ? "
                            "ORDER BY coalesce(started, '') DESC, id DESC LIMIT ?", (name, limit)).fetchall()
    return [{"key": r["key"], "status": r["status"], "at": r["started"], "summary": json.loads(r["body"]).get("summary", "")}
            for r in rows]


def acknowledge(store: Store, name: str, kind: str, keys: list[str], at: str | None = None) -> int:
    """Mark input handled (mail ids after a run that exited 0; ids copied over from an old
    watcher). Returns how many were new."""
    at = at or now_stamp()
    keys = [k for k in dict.fromkeys(str(k).strip() for k in keys) if k]
    if not keys:
        return 0
    with store.write() as conn:
        before = conn.total_changes
        conn.executemany("INSERT OR IGNORE INTO job_seen (job, kind, key, time) VALUES (?, ?, ?, ?)",
                         [(name, kind, k, at) for k in keys])
        n = conn.total_changes - before
        if n:
            store.touch_export()
    return n


def seen(store: Store, name: str, kind: str | None = None) -> list[dict]:
    """Acknowledged input of a job, oldest first: [{kind, key, time}] (`todo job seen`)."""
    with store._reader() as conn:
        rows = conn.execute("SELECT kind, key, time FROM job_seen WHERE job = ?" + (" AND kind = ?" if kind else "")
                            + " ORDER BY time, key", (name, kind) if kind else (name,)).fetchall()
    return [{"kind": r[0], "key": r[1], "time": r[2]} for r in rows]


def seen_keys(store: Store, name: str, kind: str = "mail") -> set[str]:
    with store._reader() as conn:
        return {r[0] for r in conn.execute("SELECT key FROM job_seen WHERE job = ? AND kind = ?", (name, kind))}


# --- busy ----------------------------------------------------------------------------

def unit_names(list_units_output: str) -> set[str]:
    """Service and scope names (without the suffix) from `systemctl list-units --plain` output.
    Timers are left out: a generated `todo-job-NAME.timer` waiting for its next run is not a
    running job, and Pause all must never stop it (MTD-tezxy6: it stopped every job's timer)."""
    out = set()
    for line in list_units_output.splitlines():
        m = re.match(r"(\S+)\.(service|scope)$", line.split()[0] if line.split() else "")
        if m:
            out.add(m.group(1))
    return out


def active_units() -> set[str]:
    """Names (without .service/.scope) of active user units that can be a running job."""
    r = subprocess.run(["systemctl", "--user", "list-units", "--plain", "--no-legend", "--state=active,activating",
                        "--no-pager", "todo-job-*", "todo-jobtimer-*"], capture_output=True, text=True)
    return unit_names(r.stdout)


def claude_processes(proc: Path = Path("/proc")) -> list[dict]:
    """Running `claude -p` / `claude --print` processes: {pid, cwd, job} (job = MAGICTODO_JOB or None)."""
    found = []
    for d in proc.iterdir():
        if not d.name.isdigit():
            continue
        try:
            argv = (d / "cmdline").read_bytes().split(b"\0")
            cwd = os.path.realpath(os.readlink(d / "cwd"))
        except OSError:
            continue
        # argv[0] may be `node`, with the claude script as the next word
        words = [Path(a.decode(errors="replace")).name for a in argv[:2]]
        if "claude" not in words or not any(a in (b"-p", b"--print") for a in argv[1:]):
            continue
        try:
            env = (d / "environ").read_bytes().split(b"\0")
        except OSError:
            env = []
        job = next((e.split(b"=", 1)[1].decode(errors="replace") for e in env if e.startswith(b"MAGICTODO_JOB=")), None)
        found.append({"pid": int(d.name), "cwd": cwd, "job": job})
    return found


def own_unit(cgroup: Path = Path("/proc/self/cgroup")) -> str | None:
    """The systemd service or scope this process runs in (without the suffix), or None."""
    try:
        last = cgroup.read_text().strip().splitlines()[-1].rsplit("/", 1)[-1]
    except (OSError, IndexError):
        return None
    m = re.fullmatch(r"(.+)\.(service|scope)", last)
    return m.group(1) if m else None


def busy(store: Store, name: str, units: set[str] | None = None, procs: list[dict] | None = None,
         me: str | None = ...) -> list[str]:
    """Why the job is busy (empty: it is not): a `todo-job-NAME`, `todo-jobtimer-NAME` or
    `todo-jobtimer-NAME--LABEL` service is active, or a `claude -p` process has MAGICTODO_JOB=NAME or its cwd under the job's folder.
    The caller's own unit (`me`, default from /proc/self/cgroup) never counts: a scheduled run
    executes inside todo-jobtimer-NAME.service and would otherwise always see itself (kp5h).
    Unit and process lists can be passed in (tests)."""
    job = get(store, name)
    units = active_units() if units is None else units
    me = own_unit() if me is ... else me
    units = units - {me}
    procs = claude_processes() if procs is None else procs
    timer = f"todo-jobtimer-{name}"   # external jobs' generated services: NAME, or NAME--LABEL for --at entries
    why = [f"unit {u} is active" for u in sorted(units)
           if u == f"todo-job-{name}" or u == timer or u.startswith(timer + "--")]
    root = Path(job["cwd"])
    for p in procs:
        under = Path(p["cwd"]) == root or root in Path(p["cwd"]).parents
        if p["job"] == name or under:
            why.append(f"claude -p (pid {p['pid']}) in {p['cwd']}")
    return why
