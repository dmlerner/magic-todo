"""Managed jobs' triggers in the `todo-jobs` poll: mail, retries, acknowledging input
(docs/claude-automations-design.md, "Triggers" and "The runner" steps 5 and 6; MTD-yd4wua).

Schedules are not here: they are generated systemd timers (jobtimer.py). No AI calls.

**Mail** (mailwatch's rules, per job): one Gmail search per pass, `(<query>) after:<baseline - 1 h>`
(Gmail's `after:` with epoch seconds is exact; the hour covers clock skew), minus ids already
acknowledged (`job_seen` kind `mail`) or seen to be older than the baseline (kind `mail-before`).
The baseline is when the mail trigger was added (`jobs.extra.mail_since`; else the job's
`created`): old mail is never replayed. New mail fires a run, unless one is going (mail that
arrives mid-run goes to the next run). The run itself gathers the unseen mail just before it
starts (`unseen_mail`), so whatever fires it (this poll, the job's timer, Retry) the session sees
every unhandled message; its ids are on the run (`input.mail`) and are acknowledged only when the
run ends `done` or `needs-alex` (exit 0): in `jobrun.contract`, again after `todo job run`
returns, and by every poll (`ack_finished`), all idempotent. A pass whose search ran clean and found
nothing to do checks the job in (`jobs.check`, as mailwatch's polls did), so a quiet mail job is not
`stale`; a pass that is waiting on a retry or on Gmail does not, so a `failed` state stays visible.

**Firing** = a transient unit `todo-jobfire-NAME` running `todo-job run NAME --reason ...` (the
poller's own unit is a oneshot, which would kill a child it left behind); the runner then starts
the session unit `todo-job-NAME` as for any caller. A unit that is already active is never started
twice, and nothing fires while the runner's gates would only skip it (paused, running, caps).

**Retries** (managed jobs only; external callers' next cron or timer run is theirs): a run that
`failed` or was `blocked` by the session retries 15 min, 1 h and 4 h after it
(`runner.retry_delay_min`); after the fourth bad run in a row the job is flagged `failing` (one
push from health) and its input stays unacknowledged until 3b's daily retry or Retry. A run with no
STATUS line is never rerun (it could send the same mail twice: the runner flags it failing). A run
`blocked` in preflight (a dependency down; no attempt used) is rechecked every pass, repairs
included, and fires as soon as the check passes; blocked over an hour flags `failing`, and the
rechecks go on. While the usage limit is reached nothing fires. After Alex stops a run, the mail
it had waits for Retry; newer mail still fires.

**Follow-ups, answers, daily retry** (3b, MTD-nfuduz). A follow-up (`job_due`: a run's `DUE:` lines,
`todo job due`) fires when its time comes (a bare date: 09:00 that day), never sooner than 2 h
after the end of the job's last run (no loops). Alex's answer to an Ask Alex ticket in the job's
Pebble project (`pebble.answered`: open, last comment his answer from the app) fires a run with
the ticket and the answer as its reason; acknowledged (`job_seen` kind `answer`, key
`ID@answer-time`) like mail. A run gathers both as input (`input.due`, `input.answers`), as it does
mail. A job out of retries (failing) is retried once a day, 24 h after its newest bad run, until a
run is good or Alex taps Retry; meanwhile new mail, answers and follow-ups wait for that retry
(which sees them all). A run with no STATUS line is still never rerun.
"""

from __future__ import annotations

import datetime as dt
import json
import os
import re
import subprocess
from pathlib import Path

from . import jobs, pebble, runner
from .model import TodoError, now_stamp
from .store import PROJECT_ROOT, Store

SPAM_PYTHON = Path.home() / "gdrive/life/devtools/spam/venv/bin/python"
QUERY_SCRIPT = PROJECT_ROOT / "magictodo" / "gmail_query.py"
SHIM = PROJECT_ROOT / "bin" / "todo-job"
SKEW_S = 3600
MAX_MAIL = 200
RETRY_BASE_MIN = 15
MAX_RETRIES = 3                 # 15 min, 1 h, 4 h; then failing
BLOCKED_FAILING_S = 3600        # preflight-blocked this long: failing (rechecks go on)
DAILY_RETRY_S = 24 * 3600       # a failing job (out of retries) is retried this long after its newest bad run
FOLLOWUP_GAP_S = 2 * 3600       # a follow-up never fires sooner than this after the job's last run
DUE_DAY_TIME = "09:00"          # a follow-up with a bare date is due at this local time
FIRE_PREFIX = "todo-jobfire-"


def fire_unit(name: str) -> str:
    return f"{FIRE_PREFIX}{name}"


# --- mail ------------------------------------------------------------------------------------

def search_mail(query: str, skip: set[str]) -> list[dict]:
    """Gmail search through gmail_query.py in the spam venv. Raises TodoError when Gmail fails.
    Tests replace this module attribute."""
    try:
        r = subprocess.run([str(SPAM_PYTHON), "-I", str(QUERY_SCRIPT), query, "--max", str(MAX_MAIL), "--skip-stdin"],
                           input="\n".join(sorted(skip)), capture_output=True, text=True, timeout=120)
    except (OSError, subprocess.SubprocessError) as e:
        raise TodoError(f"Gmail query failed: {type(e).__name__}: {e}") from None
    if r.returncode:
        raise TodoError(f"Gmail query failed: {(r.stderr.strip().splitlines() or ['exit ' + str(r.returncode)])[-1][:200]}")
    try:
        return json.loads(r.stdout)
    except ValueError:
        raise TodoError(f"Gmail query gave no JSON: {r.stdout[:120]!r}") from None


def baseline(job: dict) -> dt.datetime:
    stamp = job["extra"].get("mail_since") or job["created"]
    t = dt.datetime.fromisoformat(stamp)
    return t.astimezone() if t.tzinfo is None else t


def unseen_mail(store: Store, job: dict, since: dt.datetime | None = None, record: bool = True) -> list[dict]:
    """The job's mail not yet acknowledged, oldest first. `since` replaces the baseline (the dry
    run's --since); `record`: remember ids older than the baseline, so later passes skip them."""
    query = job["triggers"].get("mail")
    if not query:
        return []
    start = int((since or baseline(job)).timestamp())
    skip = jobs.seen_keys(store, job["name"], "mail")
    if since is None:
        skip |= jobs.seen_keys(store, job["name"], "mail-before")
    msgs = search_mail(f"({query}) after:{start - SKEW_S}", skip)
    old = [m["id"] for m in msgs if m["internal"] < start]
    if old and record and since is None:
        jobs.acknowledge(store, job["name"], "mail-before", old)
    return sorted((m for m in msgs if m["internal"] >= start and m["id"] not in skip), key=lambda m: m["internal"])


def mail_line(m: dict) -> str:
    """One message as the prompt and the dry run show it (mailwatch's format)."""
    return f"- id {m['id']} (thread {m.get('thread', '')}) | {m.get('date', '')} | {m.get('from', '')} | {m.get('subject', '')}"


# --- follow-ups --------------------------------------------------------------------------------

def due_time(due: str) -> dt.datetime:
    """A follow-up's time: YYYY-MM-DDTHH:MM local, or a bare date at DUE_DAY_TIME."""
    return dt.datetime.fromisoformat(due if "T" in due else f"{due}T{DUE_DAY_TIME}").astimezone()


def due_followups(store: Store, name: str, now: dt.datetime) -> list[tuple[str, str]]:
    """The job's follow-ups whose time has come, oldest first."""
    return [(d, t) for d, t in jobs.pending_due(store, name) if due_time(d) <= now]


# --- Ask Alex answers ---------------------------------------------------------------------------

def answer_key(a: dict) -> str:
    """`job_seen` key of one answer: a new answer after a withdrawn one is new input."""
    return f"{a['id']}@{a['time'].astimezone(dt.timezone.utc).isoformat(timespec='milliseconds')}"


def is_zz(text: str) -> bool:
    return text.strip().lower().startswith("zz")


def answer_owner(store: Store, root: Path, a: dict, runs: dict) -> str | None:
    """Which managed job an answered ticket of project `root` belongs to: the only managed job of
    that project; else the job whose run filed it (the runner's own ticket), or the one job whose
    runs created it (two jobs running at once both record it: then neither counts); else the one
    its text names in backticks; else the one job whose own folder is in that project (its `cwd`'s
    project, e.g. `health-billing` in health/billing over `clinic-bill`, whose folder is elsewhere
    and only files its tickets there; 3g); else the oldest. ZZ test tickets go only to `zz` jobs
    and real ones only to real jobs, so a test never starts a live job. None in a project the
    backlog worker works (magic-todo, or set on by hand; backlog.takes_answers, MTD-ry4jdh): its
    judge starts a session on the answered ticket instead."""
    from . import backlog
    if backlog.takes_answers(root):
        return None
    sharing = [j for j in jobs.listing(store) if j["kind"] == "managed"
               and pebble.project_root(j["tickets"] or j["cwd"]) == root
               and is_zz(j["name"]) == bool(re.match(r"\s*zz test\b", a["title"], re.I))]
    if len(sharing) <= 1:
        return sharing[0]["name"] if sharing else None
    names = {j["name"] for j in sharing}
    created = set()
    for r in reversed(list(runs.values())):
        if r.get("job") not in names:
            continue
        if r.get("ask") == a["id"]:
            return r["job"]
        if any(t.get("id") == a["id"] for t in r.get("tickets") or []):
            created.add(r["job"])
    if len(created) == 1:
        return created.pop()
    text = f"{a['title']}\n{a['description']}"
    for j in sharing:
        if f"`{j['name']}`" in text:
            return j["name"]
    home = [j for j in sharing if pebble.project_root(j["cwd"]) == root]
    if len(home) == 1:
        return home[0]["name"]
    return min(sharing, key=lambda j: j["created"])["name"]


def unseen_answers(store: Store, job: dict, runs: dict | None = None) -> list[dict]:
    """Alex's answers to Ask Alex tickets of the job's Pebble project that no session picked up
    and no done / needs-alex run of this job had, given after the job was registered (old answers
    are never replayed), oldest first: [{id, title, answer, time (ISO), key, project}]."""
    root = pebble.project_root(job["tickets"] or job["cwd"])
    if root is None:
        return []
    runs = store.runs() if runs is None else runs
    since = baseline_answers(job)
    seen = jobs.seen_keys(store, job["name"], "answer")
    out = []
    for a in pebble.answered(root):
        key = answer_key(a)
        if a["time"] < since or key in seen or answer_owner(store, root, a, runs) != job["name"]:
            continue
        out.append({"id": a["id"], "title": a["title"], "answer": a["answer"][:2000],
                    "time": a["time"].isoformat(timespec="seconds"), "key": key, "project": str(root)})
    return out


def baseline_answers(job: dict) -> dt.datetime:
    t = dt.datetime.fromisoformat(job["extra"].get("answers_since") or job["created"])
    return t.astimezone() if t.tzinfo is None else t


def answer_line(a: dict) -> str:
    return f"- {a['id']} \"{a['title'][:150]}\": Alex answered {a['time'][:16].replace('T', ' ')}: {a['answer']}"


# --- acknowledging -------------------------------------------------------------------------------

def ack_run(store: Store, key: str) -> int:
    """Acknowledge a finished run's input (mail ids, answers) when it ended done / needs-alex.
    Idempotent."""
    from .jobrun import FINAL_OK
    r = store.runs().get(key) or {}
    inp = r.get("input") or {}
    mail = [m["id"] for m in inp.get("mail", [])]
    answers = [a["key"] for a in inp.get("answers", [])]
    if r.get("status") not in FINAL_OK or not (mail or answers) or r.get("acked") or not r.get("job"):
        return 0
    n = jobs.acknowledge(store, r["job"], "mail", mail) + jobs.acknowledge(store, r["job"], "answer", answers)
    with runner.state_lock(store) as box:
        rr = box["state"]["runs"].get(key)
        if rr is not None:
            rr["acked"] = now_stamp()
    return n


def ack_finished(store: Store, runs: dict | None = None) -> list[str]:
    """Every pass: acknowledge any done / needs-alex run whose input is still open (the unit
    died between its status and the acknowledgement)."""
    from .jobrun import FINAL_OK
    runs = store.runs() if runs is None else runs
    done = []
    for key, r in runs.items():
        inp = r.get("input") or {}
        if r.get("job") and r.get("status") in FINAL_OK and (inp.get("mail") or inp.get("answers")) and not r.get("acked"):
            ack_run(store, key)
            done.append(key)
    return done


# --- deciding --------------------------------------------------------------------------------

def job_runs(runs: dict, name: str) -> list[dict]:
    """The job's runner runs, oldest first, without `skipped` ones and external reports."""
    return [r for r in runs.values() if r.get("job") == name and not r.get("external") and r.get("status") != "skipped"]


def preflight_blocked(r: dict) -> bool:
    return r.get("status") == "blocked" and not r.get("attempts") and not r.get("quota_wait") and not r.get("quota_until")


def _time(r: dict) -> dt.datetime:
    t = dt.datetime.fromisoformat(r.get("finished") or r.get("at"))
    return t.astimezone() if t.tzinfo is None else t


def first_reason(r: dict) -> str:
    """What the first run of a bad streak was for (a retry's reason repeats it, once)."""
    why = (r.get("reason") or "").split("; first run was for: ")[-1]
    return f"; first run was for: {why[:200]}" if why else ""


def decide(store: Store, job: dict, now: dt.datetime, *, runs: dict, cfg: dict, units: set[str],
           since: dt.datetime | None = None, dry_run: bool = False) -> dict:
    """What the poll should do for one job now: {action: fire|wait|none, why, reason?, mail?,
    flag?}. `flag` asks the caller to flag the job failing. No side effects in a dry run."""
    from . import jobrun
    name = job["name"]
    out = {"name": name, "action": "none", "why": ""}
    if job["kind"] != "managed" or job["retired"]:
        return {**out, "why": "external: its own schedule runs it" if not job["retired"] else "retired"}
    if jobrun.paused_path().exists():
        return {**out, "why": "Pause all is on"}
    if job["paused"]:
        return {**out, "why": f"{jobs.state(job, now.date())} (by {job['paused'].get('by', '?')})"}
    if job["ends"] and job["ends"][:10] < now.date().isoformat():
        return {**out, "why": f"ended {job['ends']}"}
    active = [u for u in (fire_unit(name), f"todo-jobtimer-{name}", jobrun.unit_name(name)) if u in units]
    live = [r for r in job_runs(runs, name) if r["status"] in jobrun.LIVE]
    if active or live:
        return {**out, "why": f"running ({active[0] if active else live[-1]['status']})"}
    quota = runner.quota_block(runs, now)
    if quota:
        return {**out, "action": "wait", "why": f"usage limit until {quota}"}

    hist = job_runs(runs, name)
    newest = hist[-1] if hist else None
    reason = ""
    if newest and preflight_blocked(newest):
        streak = []
        for r in reversed(hist):
            if not preflight_blocked(r):
                break
            streak.append(r)
        first = _time(streak[-1])
        flag = (now - first).total_seconds() >= BLOCKED_FAILING_S and not job["extra"].get("failing")
        if dry_run:
            return {**out, "action": "wait", "why": f"blocked since {first:%m-%d %H:%M}: {newest.get('blocked', '')[:150]}; "
                                                     "a live pass rechecks its dependencies"}
        problems, notes = jobrun.preflight(job, newest.get("prompt_file") or job["prompt_file"])
        if problems:
            return {**out, "action": "wait", "why": f"still blocked: {problems[0][:200]}",
                    **({"flag": f"blocked over an hour: {problems[0][:200]}"} if flag else {})}
        reason = f"retry: {newest.get('blocked', 'the dependency')[:120]} is fixed ({'; '.join(notes)[:120]})"
        reason += first_reason(streak[-1])
    elif newest and newest["status"] in ("failed", "blocked"):
        if newest.get("no_status"):
            return {**out, "why": "the last run ended without a STATUS line: no automatic rerun (flagged failing)"}
        bad, first = 0, newest
        for r in reversed(hist):
            if r["status"] not in ("failed", "blocked"):
                break
            bad += 1 if r.get("attempts") else 0
            first = r
        last_why = (newest.get('error') or newest.get('blocked') or newest.get('summary') or '')[:150]
        if bad > MAX_RETRIES:
            flag = {"flag": f"{bad} bad runs in a row, out of retries"} if not job["extra"].get("failing") else {}
            daily = _time(newest) + dt.timedelta(seconds=DAILY_RETRY_S)
            if now < daily:   # failing: new mail, answers and follow-ups wait for the daily retry
                return {**out, "why": f"{bad} bad runs in a row: out of retries; daily retry at {daily:%m-%d %H:%M} "
                                      "(or Retry)", **flag}
            out.update(flag)
            reason = f"daily retry ({bad} bad runs in a row) after the last run {newest['status']}: {last_why}"
        else:
            due = _time(newest) + dt.timedelta(minutes=runner.retry_delay_min(bad, RETRY_BASE_MIN))
            if now < due:
                return {**out, "action": "wait", "why": f"retry {bad} of {MAX_RETRIES} at {due:%m-%d %H:%M} after {newest['status']}"}
            reason = f"retry {bad} of {MAX_RETRIES} after the last run {newest['status']}: {last_why}"
        reason += first_reason(first)

    mail = []
    if job["triggers"].get("mail"):
        try:
            mail = unseen_mail(store, job, since=since, record=not dry_run)
        except TodoError as e:
            if not reason:
                return {**out, "action": "wait", "why": str(e)}
    # Alex stopped the last run: the input it had waits for Retry; only newer input fires.
    had = (newest.get("input") or {}) if newest and newest["status"] == "stopped" else {}
    stopped = {m["id"] for m in had.get("mail", [])} | {a["key"] for a in had.get("answers", [])}
    triggers, hold = [], ""
    fresh = [m for m in mail if m["id"] not in stopped]
    if fresh:
        subj = "; ".join(m.get("subject", "")[:60] for m in fresh[:3])
        triggers.append(f"mail: {len(fresh)} new message(s): {subj}")
    answers = [a for a in unseen_answers(store, job, runs) if a["key"] not in stopped]
    if answers:
        triggers.append("answer: " + "; ".join(f"Alex answered {a['id']} ({a['title'][:80]}): {a['answer'][:300]}"
                                               for a in answers[:3]))
    due = due_followups(store, name, now)
    if due:
        ran = [r for r in hist if r.get("attempts")]
        after = _time(ran[-1]) + dt.timedelta(seconds=FOLLOWUP_GAP_S) if ran else None
        what = "; ".join(f"{d} {t[:100]}" for d, t in due[:3])
        if after and now < after:
            hold = f"follow-up due ({what}); not before {after:%m-%d %H:%M}, 2 h after the last run"
        else:
            triggers.append(f"follow-up due: {what}")
    if not reason:   # a retry's run gathers all of these anyway; its reason stays the retry's
        reason = "; ".join(triggers)
    if not reason:   # `checked`: its mail search ran clean and nothing is wrong: a check-in, as mailwatch's polls were
        return {**out, "action": "wait" if hold else "none", "why": hold or "nothing new", "mail": mail,
                "checked": bool(job["triggers"].get("mail"))}
    why = jobrun.gate(store, job, runs, cfg, now.date())
    if why:
        return {**out, "action": "wait", "why": f"would be skipped: {why}", "mail": mail}
    return {**out, "action": "fire", "why": reason, "reason": reason, "mail": mail}


# --- firing ----------------------------------------------------------------------------------

def fire_env(store: Store) -> dict:
    from .jobtimer import CARRY_ENV, data_dir_of
    env = {k: os.environ[k] for k in CARRY_ENV if os.environ.get(k)}
    env["MAGICTODO_DATA"] = str(data_dir_of(store))
    return env


def launch(store: Store, job: dict, reason: str) -> None:
    """Start `todo-job run NAME --reason REASON` in the transient unit todo-jobfire-NAME.
    Tests replace this module attribute."""
    from .jobhealth import seconds
    from .jobrun import unit_env
    from .runner import RUN_PATH, RUN_SLICE
    unit_env()
    limit = int((seconds(job["max_runtime"]) or 7200) + 1800)
    cmd = ["systemd-run", "--user", "--collect", "--quiet", f"--unit={fire_unit(job['name'])}",
           f"--property=RuntimeMaxSec={limit}", "--property=SuccessExitStatus=75",
           "--property=Nice=10",   # background, like runner.start_unit (todo 6dwr)
           f"--slice={RUN_SLICE}",  # the shared run budget (todo hjhf)
           f"--working-directory={PROJECT_ROOT}",
           f"--setenv=PATH={RUN_PATH}", f"--setenv=HOME={Path.home()}",
           *(f"--setenv={k}={v}" for k, v in fire_env(store).items()),
           str(SHIM), "run", job["name"], "--reason", reason[:1000]]
    subprocess.run(cmd, check=True, timeout=60, capture_output=True, text=True)


def active_units() -> set[str]:
    """Active units that mean a job is going: the runner's sessions plus the fire and timer services.
    Not the `todo-job-NAME.timer` itself: waiting for its next run, it shares the session unit's
    name and made every managed job with a schedule look `running` forever (MTD-tezxy6)."""
    r = subprocess.run(["systemctl", "--user", "list-units", "--plain", "--no-legend", "--state=active,activating",
                        "--no-pager", "todo-job-*", f"{FIRE_PREFIX}*", "todo-jobtimer-*"],
                       capture_output=True, text=True)
    return jobs.unit_names(r.stdout)


def poll(store: Store, now: dt.datetime | None = None, *, units: set[str] | None = None) -> dict:
    """One live pass over the managed jobs: acknowledge, decide, fire. {name: {action, why}}."""
    from .dispatch import config
    from .jobrun import unit_env
    unit_env()
    now = now or dt.datetime.now().astimezone()
    units = active_units() if units is None else units
    runs = store.runs()
    ack_finished(store, runs)
    cfg = config()
    out = {}
    for job in jobs.listing(store):
        if job["kind"] != "managed":
            continue
        try:
            d = decide(store, job, now, runs=store.runs(), cfg=cfg, units=units)
            if d.get("flag"):
                jobs.flag_failing(store, job["name"], d["flag"])
            if d.get("checked"):   # looked at its mail, nothing to do: keeps a quiet mail job from going stale
                jobs.check(store, job["name"])
            if d["action"] == "fire":
                try:
                    launch(store, job, d["reason"])
                    units = units | {fire_unit(job["name"])}
                    d["why"] = f"fired: {d['why']}"
                except (subprocess.SubprocessError, OSError) as e:
                    err = getattr(e, "stderr", "") or str(e)
                    d = {**d, "action": "error", "why": f"could not fire: {str(err).strip()[:200]}"}
        except Exception as e:   # one job's trouble must not stop the others
            d = {"name": job["name"], "action": "error", "why": f"{type(e).__name__}: {e}"[:300]}
        out[job["name"]] = {"action": d["action"], "why": d["why"]}
    return out


def dry_run(store: Store, names: list[str], since: dt.datetime | None = None,
            now: dt.datetime | None = None) -> str:
    """`todo-jobs poll --dry-run NAME --since 30d`: what would fire, changing nothing."""
    from . import jobtimer
    from .dispatch import config
    now = now or dt.datetime.now().astimezone()
    runs, cfg = store.runs(), config()
    try:
        units = active_units()
    except OSError:
        units = set()
    lines = []
    for name in names:
        job = jobs.get(store, name)
        lines.append(f"{name} ({job['kind']}, {jobs.state(job, now.date())})")
        if job["triggers"].get("mail"):
            start = since or baseline(job)
            try:
                mail = unseen_mail(store, job, since=since, record=False)
                lines.append(f"  mail: {len(mail)} unacknowledged since {start:%Y-%m-%d %H:%M} "
                             f"({job['triggers']['mail']})")
                lines += [f"    {mail_line(m)}" for m in mail]
            except TodoError as e:
                lines.append(f"  mail: {e}")
        if jobtimer.calendars(job):
            st = jobtimer.status(name)
            lines.append(f"  schedule: {jobtimer.describe(job)}: "
                         + (f"timer {st['active']}, next {st['next'] or '?'}, last {st['last'] or 'never'}" if st
                            else "no generated timer yet (the next todo-jobs pass or `todo job timers --sync` writes it)"))
        for due, text in jobs.pending_due(store, name):
            lines.append(f"  follow-up: {due} {text}" + (" (due now)" if due_time(due) <= now else ""))
        root = pebble.project_root(job["tickets"] or job["cwd"])
        answers = unseen_answers(store, job, runs)
        lines.append(f"  answers: {len(answers)} not picked up in {root}" if root else
                     f"  answers: no Pebble project at {job['tickets'] or job['cwd']}")
        lines += [f"    {answer_line(a)[:300]}" for a in answers]
        d = decide(store, job, now, runs=runs, cfg=cfg, units=units, since=since, dry_run=True)
        lines.append(f"  now: {'would fire' if d['action'] == 'fire' else d['action']}: {d['why']}")
    return "\n".join(lines)
