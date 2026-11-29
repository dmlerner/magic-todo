"""Phase 4 of the Claude jobs work (MTD-ehf7n6): the per-run sandbox for a job session.

A job with `sandbox on` (`todo job set NAME --sandbox on`) runs its session with Claude Code's
built-in sandbox and file-tool rules, built here from the job's `cwd`, `tickets`, `writes`, `uses`
and the private list (docs/claude-automations-design.md, "Restrictions"; docs/sandbox.md):

- Bash runs in the sandbox (bubblewrap): reads everything but the private list; writes only the
  job's folders and a per-run temp dir; no localhost (Linux default), and the desktop's own LAN and
  tailnet names and addresses are in `deniedDomains`; no unix sockets; no unsandboxed retry.
- The file tools ignore the sandbox, so the session runs in `dontAsk` mode: only the tools listed
  in `allow` run, Edit/Write only inside the job's folders, and `deny` rules (which win) keep the
  private list unreadable and the prompt file and `CLAUDE.md` read-only.
- Browser jobs (`chrome9333`) get every unix socket (on Linux the sandbox cannot allow one socket by
  path) with every socket folder hidden (`socket_mask`: /run, /var/snap, /tmp/.X11-unix, ... plus
  whatever `ss -xl` lists when the run starts) except webdrive's `~/.local/run/`. The runner starts
  webdrive's daemon outside the sandbox and keeps it up during the run (`WebdriveKeeper`); the daemon
  itself checks a sandboxed caller's job and `--out` paths (MTD-7bpsky). `fax` jobs too since
  MTD-oqe1wc: fax.py goes through webdrive (`upload` sends the PDFs; the daemon reads them as the job
  sees them), a fax job gets gmail's access (the FaxZero confirm email) and may append to FAX_LOG.

Jobs stay off by default: each live job is switched on one at a time after its history is replayed
(`bin/replay-restrictions.py`) and a week without a refusal it needed.
"""
from __future__ import annotations

import json
import os
import socket
import subprocess
import tempfile
import threading
from pathlib import Path

HOME = Path.home()
MODES = ("on", "off")
BROWSER_USES = ("chrome9333", "fax")   # drive the automation Chrome: need the socket mask
# Uses that still force a run out of the sandbox, and why (shown on the run). Empty since fax.py went
# through webdrive (MTD-oqe1wc); kept for the next one.
UNSANDBOXABLE: dict[str, str] = {}
# A use that needs another's access: fax opens FaxZero's confirm link from Gmail (fax.py confirm/wait).
IMPLIED_USES = {"fax": ["gmail"]}
# The fax skill's one-line-per-fax log, read by the Outbox (outbox.FAX_LOG). Outside the private data
# dir: a file re-allowed inside a hidden folder stays read-only in the sandbox.
FAX_LOG = "~/.local/state/magic-todo/faxes.jsonl"

# webdrive (beancount automation/webdrive_daemon.py): its socket folder is the one left visible.
WEBDRIVE_ROOT = "~/gdrive/life/finance/ledger/beancount"
WEBDRIVE_RUNDIR = "~/.local/run"            # = webdrive_daemon.RUNDIR
WEBDRIVE_SOCK = WEBDRIVE_RUNDIR + "/webdrive-9333.sock"
# Folders that hold the machine's unix sockets, hidden from a browser job (which must be allowed all
# unix sockets). `socket_mask` adds whatever else `ss -xl` lists when the run starts. Abstract
# sockets (@...) need nothing: the sandbox has its own network namespace (tested 2026-11-19).
SOCKET_DIRS = ["/run", "/var/run", "/var/snap", "/var/spool/postfix", "/tmp/.X11-unix", "/tmp/tmux-{uid}",
               "/run/user/{uid}"]

# Read by nothing a job runs (design: "the private list"). `~/.config` minus PRIVATE_CONFIG_OK
# and what a job's `uses` need (CONFIG_FOR_USES).
PRIVATE = [
    "~/.ssh", "~/.gnupg", "~/.config", "~/.pki", "~/.netrc", "~/.git-credentials", "~/.docker",
    "~/.aws", "~/.kube", "~/.password-store", "~/.local/share/keyrings",
    "~/.claude/.credentials.json", "~/.claude/settings.json", "~/.claude/settings.local.json",
    "~/.claude.json", "~/.claude/projects",
    "~/.local/share/magic-todo", "~/homeassistant",
    "~/gdrive/life/devtools/credentials",
]
PRIVATE_CONFIG_OK = ["~/.config/sapling", "~/.config/git"]   # `sl commit` needs its username
GMAIL_TOKEN = "~/gdrive/life/devtools/spam/token.pickle"
GMAIL_CREDS = "~/gdrive/life/devtools/spam/credentials.json"
# The gmail guard's log and lock (its daily caps). Outside the private data dir: a file re-allowed
# inside a hidden folder stays read-only in the sandbox (tested 2026-11-19), so it moved there.
GMAIL_GUARD = ["~/.local/state/gmail-guard/gmail-guard.jsonl", "~/.local/state/gmail-guard/gmail-guard.lock"]
CONFIG_FOR_USES = {"gmail": ["~/.config/gmail-skill"]}
# The Gmail token is private unless the job uses gmail (accepted exposure: a gmail job can read it).
PRIVATE_UNLESS = {"gmail": [GMAIL_TOKEN, GMAIL_CREDS]}

# The desktop's own names and addresses: `deniedDomains` takes hosts, not CIDRs (tested 2026-11-10),
# so each is listed. localhost is already unreachable inside the sandbox on Linux; listed anyway.
LOCAL_HOSTS = [
    "localhost", "127.0.0.1", "::1", "0.0.0.0",
    "desktop", "desktop.local", "desktop.example.ts.net", "d", "d.example.ts.net",
    "192.168.1.40", "100.64.0.10", "192.168.1.1", "172.17.0.1", "172.18.0.1", "172.19.0.1",
    "homeassistant", "homeassistant.local",
]

# Tools a sandboxed session may use (dontAsk refuses the rest). Bash is confined by the sandbox;
# Edit/Write/NotebookEdit get per-folder allow rules in `settings`.
ALLOW_TOOLS = ["Bash", "Read", "Glob", "Grep", "LS", "WebFetch", "WebSearch", "TodoWrite", "Task",
               "Agent", "Skill", "ToolSearch", "TaskOutput", "BashOutput", "KillShell", "TaskStop"]


def expand(p: str) -> str:
    return os.path.normpath(os.path.expanduser(p))


def aliases(p: str) -> list[str]:
    """The path and its resolved form (`~/gdrive` is a symlink to the Insync Drive folder), so a
    rule matches whichever spelling the session uses."""
    a = expand(p)
    out = [a]
    try:
        r = str(Path(a).resolve())
    except OSError:
        r = a
    if r not in out:
        out.append(r)
    return out


def uses(job: dict) -> set[str]:
    """The job's `uses` with the ones they imply (IMPLIED_USES)."""
    out = set(job.get("uses") or [])
    for u in list(out):
        out.update(IMPLIED_USES.get(u, []))
    return out


def mode(job: dict) -> str:
    return (job.get("extra") or {}).get("sandbox") or "off"


def why_not(job: dict) -> str | None:
    """Why a job with sandbox on still runs unsandboxed, or None."""
    why = [f"uses {u}: {UNSANDBOXABLE[u]}" for u in sorted(uses(job)) if u in UNSANDBOXABLE]
    return "; ".join(why) or None


def browser(job: dict) -> bool:
    return any(u in BROWSER_USES for u in uses(job))


def live_sockets() -> list[str]:
    """Paths of the unix sockets listening now (`ss -xlH`); [] when ss fails."""
    try:
        out = subprocess.run(["ss", "-xlH"], capture_output=True, text=True, timeout=10).stdout
    except (OSError, subprocess.SubprocessError):
        return []
    return sorted({f[4] for f in (line.split() for line in out.splitlines()) if len(f) > 4 and f[4].startswith("/")})


def socket_mask(sockets: list[str] | None = None) -> list[str]:
    """What a browser job's sandbox hides so that being allowed all unix sockets reaches only
    webdrive's: SOCKET_DIRS, and for each other listening socket its per-app folder in /tmp
    (`/tmp/go2rtc-x/go2rtc.sock`: a socket made there later is hidden too) or else the socket itself."""
    uid = os.getuid()
    mask = [d.format(uid=uid) for d in SOCKET_DIRS]
    keep = expand(WEBDRIVE_RUNDIR)
    for s in live_sockets() if sockets is None else sockets:
        if s.startswith(keep + "/") or any(s == m or s.startswith(m + "/") for m in mask):
            continue
        parent = os.path.dirname(s)
        target = parent if os.path.dirname(parent) == "/tmp" else s
        if target not in mask:
            mask.append(target)
    return mask


def start_webdrive() -> tuple[bool, str]:
    """Start webdrive's daemon outside the sandbox (its own systemd unit, so the run's unit ending
    does not take it down). The job's name stays out of its environment: it takes it per request."""
    root = expand(WEBDRIVE_ROOT)
    env = {k: v for k, v in os.environ.items() if k != "MAGICTODO_JOB"}
    try:
        r = subprocess.run([os.path.join(root, "venv/bin/python"), "-m", "automation.webdrive_daemon", "start"],
                           cwd=root, env=env, capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.SubprocessError) as e:
        return False, f"{type(e).__name__}: {e}"
    return r.returncode == 0, (r.stdout.strip() or r.stderr.strip())[-200:]


def webdrive_alive(sock: str | None = None) -> bool:
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.settimeout(2)
    try:
        s.connect(sock or expand(WEBDRIVE_SOCK))
        s.sendall(b'{"op": "ping"}\n')
        return b'"ok": true' in s.recv(4096)
    except OSError:
        return False
    finally:
        s.close()


class WebdriveKeeper:
    """While a sandboxed browser run goes, start webdrive's daemon again whenever it is gone (it
    exits after 30 idle minutes and when its code changes; the sandboxed client waits for it)."""

    def __init__(self, interval_s: float = 15.0, alive=webdrive_alive, start=start_webdrive):
        self.interval_s, self.alive, self.start_fn = interval_s, alive, start
        self.stop_ev = threading.Event()
        self.thread = threading.Thread(target=self.loop, daemon=True, name="webdrive-keeper")

    def loop(self):
        while not self.stop_ev.wait(self.interval_s):
            if not self.alive():
                self.start_fn()

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *exc):
        self.stop_ev.set()
        self.thread.join(timeout=5)


def writable(job: dict, tmp: str | None) -> list[str]:
    dirs = [job["cwd"]]
    if job.get("tickets"):
        dirs.append(job["tickets"])
    dirs += list(job.get("writes") or [])
    if tmp:
        dirs.append(tmp)
    out: list[str] = []
    for d in dirs:
        for a in aliases(d):
            if a not in out:
                out.append(a)
    return out


def read_only_files(job: dict) -> list[str]:
    """Inside the writable folders but not to be changed: the prompt file and each CLAUDE.md."""
    files = []
    if job.get("prompt_file"):
        files.append(job["prompt_file"])
    for d in [job["cwd"], job.get("tickets")] + list(job.get("writes") or []):
        if d:
            files.append(os.path.join(d, "CLAUDE.md"))
    out: list[str] = []
    for f in files:
        for a in aliases(f):
            if a not in out:
                out.append(a)
    return out


def private(job: dict) -> tuple[list[str], list[str]]:
    """(denied, re-allowed inside a denied folder) read paths for this job."""
    used = uses(job)
    deny = [a for p in PRIVATE for a in aliases(p)]
    for u, paths in PRIVATE_UNLESS.items():
        if u not in used:
            deny += [a for p in paths for a in aliases(p)]
    allow = [a for p in PRIVATE_CONFIG_OK for a in aliases(p)]
    for u in sorted(used):
        allow += [a for p in CONFIG_FOR_USES.get(u, []) for a in aliases(p)]
    return deny, allow


def extra_files(job: dict) -> list[str]:
    """Files outside the job's folders that its uses must append to."""
    used = uses(job)
    return (GMAIL_GUARD if "gmail" in used else []) + ([FAX_LOG] if "fax" in used else [])


def rule_path(p: str) -> str:
    """An absolute path in permission-rule syntax (`//abs/path`)."""
    return "/" + p if p.startswith("/") else p


def settings(job: dict, tmp: str | None = None, mask: list[str] | None = None) -> dict:
    """The `--settings` JSON for one sandboxed run of `job`. A browser job also gets all unix
    sockets with `mask` (default: `socket_mask()` now) hidden, and webdrive's client told not to
    start a daemon or reach Chrome itself (WEBDRIVE_NO_SPAWN)."""
    deny_read, allow_read = private(job)
    is_browser = browser(job)
    if is_browser:
        deny_read = deny_read + [m for m in (socket_mask() if mask is None else mask) if m not in deny_read]
    env = {**({"TMPDIR": tmp} if tmp else {}), **({"WEBDRIVE_NO_SPAWN": "1"} if is_browser else {})}
    write = writable(job, tmp)
    ro = read_only_files(job)
    # The gmail guard's daily caps live in its log, so a sandboxed `gmail send` must append to it (a
    # determined session could reset its own count: the guard is a speed bump, as designed). A fax job
    # appends one line per fax to FAX_LOG.
    extra_write = [a for p in extra_files(job) for a in aliases(p)]
    allow = list(ALLOW_TOOLS)
    for d in write:
        allow += [f"Edit({rule_path(d)}/**)", f"Write({rule_path(d)}/**)", f"NotebookEdit({rule_path(d)}/**)"]
    deny = []
    for p in deny_read:
        if p in allow_read:
            continue
        # A re-allowed path inside a denied folder (e.g. ~/.config/sapling) stays readable by Bash; the
        # Read tool cannot express "except", so it simply keeps the folder denied (nothing needs it).
        deny += [f"Read({rule_path(p)})", f"Read({rule_path(p)}/**)",
                 f"Edit({rule_path(p)})", f"Edit({rule_path(p)}/**)"]
    for f in ro:
        deny += [f"Edit({rule_path(f)})", f"Write({rule_path(f)})"]
    # WebFetch runs outside the sandbox: keep it off the desktop's own hosts too.
    deny += [f"WebFetch(domain:{h})" for h in LOCAL_HOSTS]
    return {
        "permissions": {"allow": allow, "deny": deny},
        "sandbox": {
            "enabled": True,
            "failIfUnavailable": True,
            "allowUnsandboxedCommands": False,
            "autoAllowBashIfSandboxed": True,
            "filesystem": {
                "allowWrite": write + extra_write,
                "denyWrite": ro,
                "denyRead": deny_read,
                "allowRead": allow_read,
            },
            "network": {
                # dontAsk refuses any host not allowed, so the open internet needs "*"; the denied
                # hosts still win over it (tested 2026-11-19).
                "allowedDomains": ["*"],
                "deniedDomains": list(LOCAL_HOSTS),
                # Linux cannot allow one socket by path: a browser job gets them all, and the mask
                # above hides every one but webdrive's (proven per MTD-7bpsky, docs/sandbox.md).
                "allowAllUnixSockets": is_browser,
                "allowLocalBinding": False,
            },
        },
        **({"env": env} if env else {}),
    }


def args(job: dict, settings_file: str) -> list[str]:
    """Extra claude flags for a sandboxed run (the runner's permission mode becomes dontAsk)."""
    return ["--settings", settings_file, "--strict-mcp-config"]


def settings_dir() -> Path:
    """Where the per-run settings files go: private (the session cannot read or change them)."""
    return Path(os.environ.get("MAGICTODO_SANDBOX_DIR") or HOME / ".local/share/magic-todo/sandbox")


def prepare(job: dict, key: str) -> dict:
    """What one run of `job` launches with: {"permission_mode", "args", "note", "tmp", "settings",
    "browser"}. With the sandbox on, writes the settings file (private) and makes the run's temp dir
    (in /tmp, which the session can write). The runner removes both after the run. A sandboxed
    browser job's webdrive daemon is started here, outside the sandbox (the runner keeps it up with
    `WebdriveKeeper` while `browser` is true); if it will not start, the run still goes sandboxed and
    its webdrive calls fail, which the note says."""
    off = {"permission_mode": "bypassPermissions", "args": [], "note": None, "tmp": None, "settings": None,
           "browser": False}
    if mode(job) != "on":
        return off
    reason = why_not(job)
    if reason:
        return {**off, "note": f"unsandboxed: {reason}"}
    note = "sandboxed"
    if browser(job):
        ok, detail = start_webdrive()
        note = "sandboxed (browser: socket mask, webdrive " + ("up" if ok else f"would not start: {detail}") + ")"
    tmp = tempfile.mkdtemp(prefix=f"todo-job-{job['name']}-")
    for p in extra_files(job):   # bind-mounted files must exist before the sandbox starts
        f = Path(expand(p))
        f.parent.mkdir(parents=True, exist_ok=True)
        f.touch(exist_ok=True)
    d = settings_dir()
    d.mkdir(parents=True, exist_ok=True)
    f = d / (key.replace("/", "_").replace(":", "_") + ".json")
    f.write_text(json.dumps(settings(job, tmp), indent=1))
    return {"permission_mode": "dontAsk", "args": args(job, str(f)), "note": note, "tmp": tmp,
            "settings": str(f), "browser": browser(job)}
