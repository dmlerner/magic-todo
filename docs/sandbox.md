# The job sandbox (phase 4 of the Claude jobs work)

Built 2026-11-19 for MTD-ehf7n6. Design and the decisions behind it: `docs/claude-automations-design.md`,
"Restrictions". Code: `magictodo/sandbox.py`; the runner wires it in `jobrun.inner_run` / `jobrun.run_cfg`.

## How to use it

```bash
todo job set NAME --sandbox on    # its next run is sandboxed; `off` (the default) puts it back
todo job show NAME                # "sandbox: on", or "on (but uses fax: ...)" for a fax job
```

Each run record says `sandbox: sandboxed`, `sandboxed (browser: socket mask, webdrive up)` or
`sandbox: unsandboxed: <why>`. The app's job page says "sandboxed", "not sandboxed" or "unsandboxed (...)" (no use forces that since MTD-oqe1wc). Dispatch tasks (Alex's own words) are never
sandboxed.

## What a sandboxed run gets

The runner writes a settings file per run to `~/.local/share/magic-todo/sandbox/` (private, removed after the run)
and starts `claude -p` with `--settings FILE --strict-mcp-config --permission-mode dontAsk` instead of
`bypassPermissions`. Its parts:

- **Bash runs in Claude Code's built-in sandbox** (bubblewrap): `failIfUnavailable`, no unsandboxed retry,
  auto-allowed while sandboxed.
  - Reads everything except the **private list**: `~/.ssh`, `~/.gnupg`, `~/.config` (except `sapling`, `git`, and
    `gmail-skill` for gmail jobs), `~/.pki`, `~/.netrc`, `~/.docker`, `~/.aws`, `~/.kube`, keyrings, `~/.claude`'s
    credentials, settings and transcripts, `~/.claude.json`, `~/.local/share/magic-todo` (the registry and
    database), `~/homeassistant`, `life/devtools/credentials`, and the Gmail token and OAuth client in
    `devtools/spam` unless the job uses `gmail`. A hidden folder looks empty from inside.
  - Writes only the job's `cwd`, its `tickets` project, its `writes`, and a per-run `/tmp/todo-job-NAME-*`
    directory (`TMPDIR`; removed after the run). Its prompt file and each `CLAUDE.md` in those folders are
    read-only. Anything else is "read-only file system".
  - Network: the open internet (`allowedDomains: ["*"]`), but not the desktop itself. `deniedDomains` lists
    localhost, `desktop` and its tailnet names, `d`, 192.168.1.40, 100.64.0.10, the router and the docker
    bridges, and `homeassistant`. It takes hosts, not CIDRs, so a new address must be added to
    `sandbox.LOCAL_HOSTS`. No unix sockets, so `systemd-run --user`, crontab and sudo all fail.
- **The file tools ignore the sandbox**, so `dontAsk` mode refuses every tool not in `allow`:
  - `allow`: Bash, Read, Glob, Grep, WebFetch, WebSearch, TodoWrite, Task/Agent, Skill, ToolSearch, plus
    Edit/Write/NotebookEdit inside the writable folders only.
  - `deny` (wins over allow): Read and Edit of the private list, Edit/Write of the prompt and `CLAUDE.md`s, and
    WebFetch to the desktop's hosts (WebFetch runs outside the sandbox too).
- **Refusals show on the run** like the other guards'. These count: `permission_denials`, a tool result with
  `<sandbox_violations>` (network denials come back in a result that is not an error), and "read-only file
  system". Three in one run trip the job.

## Decisions made while building (2026-11-19)

- **Opt-in per job, off by default.** The ticket says to enforce one job at a time after a replay. Turning jobs
  on is MTD-qzt8at.
- **`dontAsk` instead of `bypassPermissions`** for sandboxed runs. Deny rules alone cannot say "edit only these
  folders"; dontAsk with per-folder allow rules can. Everything else a job normally uses is in `allow`. A tool
  that turns out to be missing shows up as a refusal on the run.
- **Browser jobs**: `chrome9333` jobs run sandboxed with the socket mask since MTD-7bpsky (below). `fax` jobs
  too since MTD-oqe1wc ("Fax jobs" below).
- **Gmail inside the sandbox** needed two fixes:
  - PySocks in `devtools/spam/venv`: without it httplib2 ignores the sandbox's proxy and DNS fails.
  - The guard log moved to `~/.local/state/gmail-guard/` (old path is a symlink). A file re-allowed inside a
    hidden folder stays read-only in the sandbox, so the guard's lock and log could not be written. A gmail job
    can now write its own guard log. The guard is a speed bump by design, and the Outbox and the runner's
    refusal count still see what it sends.
- **Gap, closed by MTD-qzt8at:** the gmail guard's own trip (`bin/todo-job trip`) cannot reach the registry
  from inside, so the runner now trips the job on one loop-cap REFUSED line ("Turning it on" below).
- `bin/todo` cannot write the database from inside, by design. A sandboxed job schedules through `DUE:` lines
  and files tickets with `pb` in its own `tickets` project (both tested).

## How it was proven (2026-11-19, haiku, through `todo job run` in its systemd unit)

A `ZZ test` job (`zz-sandbox`, retired afterwards) ran four rounds.

These worked:
- Read another project's README.
- curl https://example.com: 200.
- WebFetch of a public page.
- Wrote `./ok.txt` and `$TMPDIR`.
- `pb init`/`create` in its own project, `pb ready` in magic-todo.
- `sl --version`.
- `gmail count`.
- Wrote the gmail guard log.

These were refused:
- `~/.ssh` and `~/.local/share/magic-todo` looked empty to Bash. The Read tool on `~/.ssh/known_hosts`,
  `todo.db` and `~/.config/claude/oauth-token` was denied.
- Writing to `life/personal/` failed for both Bash and the Write tool.
- Editing its prompt file and appending to `CLAUDE.md`.
- `:9333` (connection refused).
- HA `192.168.1.40:8123`, the tailnet app URL, `100.64.0.10:8377` and `192.168.1.1`, by both curl and
  WebFetch.
- `systemd-run --user` (no bus), crontab, `sudo` (no new privileges), and reading the Gmail token in a
  non-gmail job.

Every refusal was recorded on the run (after the refusal-detection fix in `runner.py`).

Tests: `tests/test_sandbox.py`, and `test_sandbox_refusals_show_on_the_run` in `tests/test_contract.py`.

## Browser jobs: the socket mask (MTD-7bpsky, 2026-11-19)

A browser job reaches the automation Chrome only through webdrive's daemon, over a unix socket. On Linux the
sandbox cannot allow one socket by path: it is all unix sockets or none, and "all" alone is an escape
(`systemd-run --user` over the user bus). So a sandboxed `chrome9333` job gets:

- **All unix sockets, every socket folder hidden** (`sandbox.socket_mask`, added to `denyRead`):
  - Always hidden: `/run` (with `/run/user/1000`, the user bus, systemd, gpg-agent, pulse, i3, tailscale,
    docker, Claude Code's own proxy sockets), `/var/run`, `/var/snap`, `/var/spool/postfix`,
    `/tmp/.X11-unix` and `/tmp/tmux-1000`.
  - Also hidden: every other socket `ss -xlH` lists when the run starts. A per-app folder in `/tmp` is hidden
    whole (`/tmp/go2rtc-x/`, `/tmp/com.google.Chrome.x/`), and anything else just the socket file
    (`/tmp/insync1000.sock`, `/usr/lib/unifi/run/mongodb-27117.sock`).
  - Abstract sockets (`@/tmp/.X11-unix/X1`, `@/tmp/dbus-...`) need no mask: the sandbox has its own network
    namespace, so none answered.
- **webdrive's socket at `~/.local/run/webdrive-9333.sock`** (was `$XDG_RUNTIME_DIR`, i.e. under `/run`). It is
  the one socket folder left visible. beancount's `automation/webdrive_daemon.py` has `WEBDRIVE_RUNDIR` to
  override it.
- **The daemon is started outside the sandbox.** `sandbox.prepare` runs `webdrive_daemon start` before the
  session. That makes its own systemd unit, so the run's unit ending does not kill it for other callers.
  `WebdriveKeeper` (in `jobrun.inner_run`) checks it every 15 s during the run and starts it again after an
  idle exit or a code change. In the sandbox `WEBDRIVE_NO_SPAWN=1` is set, so the client neither spawns a
  daemon nor runs the command locally (both would fail: no writable socket folder, no localhost). It waits up to
  90 s for the daemon, then fails with a clear message.
- **The daemon checks sandboxed callers** (beancount `webdrive_daemon.caller_of`, `sandbox_refusal`). A caller
  in another mount namespace than the daemon's (found through SO_PEERCRED's pid) is sandboxed:
  - Its job for the money-site check is `MAGICTODO_JOB` of its nearest ancestor outside the sandbox (the job's
    `claude`), not the job named in the request. So `env -u MAGICTODO_JOB` does not dodge the check.
  - An `--out` file or `WEBDRIVE_SHOTS` folder it could not write itself is refused. The check goes through
    `/proc/<pid>/root`, so the sandbox's own read-only mounts decide.
  - No symlink anywhere on an `--out` or shots path (MTD-uapm0r, 2026-11-19). The daemon resolves paths with
    its own `/`, so `$TMPDIR/x.html -> ~/.bashrc` or `$TMPDIR/d -> ~` would have passed the check and been
    written outside the job's folders. Now the folder is walked one component at a time from
    `/proc/<pid>/root` with `O_NOFOLLOW` and any symlink is refused; the command writes into a private
    staging folder (`~/.local/run/webdrive-stage/`), and the daemon then moves each file in through that
    folder fd (a fresh `O_EXCL` file renamed over the target, so a link planted after the check is
    replaced, not written through). `--ou` (argparse's abbreviation of `--out`) is refused too.
    Decision: refuse symlinks rather than resolve them inside the caller's root; job paths have none.
    Proven with a bubblewrap caller (`--ro-bind / /`, RW bind of a `/tmp/todo-job-zz-*` dir, own
    mount namespace) instead of a full Claude job, since the daemon only looks at the caller's mount
    namespace: final-component, folder and shots-folder symlinks, `--ou` and an `--out` under `~` were all
    refused with exit 2, `~/.bashrc` unchanged; `fetch` into a new subfolder, `pdf` and `open` with
    shots were delivered.
  - A caller with no job above it is refused.
  - A refusal comes back as exit 2 (`webdrive: refused: ...`), so it counts on the run.

### Decisions (2026-11-19)

- **`fax` stayed unsandboxed** until MTD-oqe1wc ported fax.py to webdrive (below).
- **The mask is computed per run** from `ss -xlH` on top of the fixed folders, not a fixed list. Names in
  `/tmp` change (Chrome's and Steam's singleton folders, go2rtc). Known gap: a socket created after the run
  starts, directly in `/tmp` or in a folder that was not hidden, would be reachable. None of the machine's
  services does that today.
- **The `--out` and job checks were not in the ticket.** Without them a sandboxed job could have written
  anywhere through the daemon, and skipped the money-site check by unsetting `MAGICTODO_JOB`.
- **If webdrive will not start, the run still goes sandboxed.** Its webdrive calls fail and the run's note says
  `webdrive would not start: ...`. It does not fall back to unsandboxed.
- **Two-factor codes from a sandboxed browser job do not work.** `otp`/`otp-peek` run in the caller, which
  cannot reach Gmail's token or Chrome from inside. No browser job uses them today.

### How it was proven (2026-11-19, haiku, `todo job run` in its systemd unit, temp data dir)

A `ZZ test` job, `zz-sbx-browser` (`--uses chrome9333 --sandbox on`), was run from this code against a temp
`MAGICTODO_DATA`. Its run note was `sandboxed (browser: socket mask, webdrive up)`.

These worked from inside:
- webdrive `open`/`text`/`close` of example.com.
- `fetch --out "$TMPDIR/zz.html"`.
- `curl https://example.com`: 200.

These were refused:
- Of 127 listening sockets from `ss -xl` (paths, abstract, and postfix's chroot names), only
  `~/.local/run/webdrive-9333.sock` answered. Outside the sandbox, 60 answer.
- `systemd-run --user`: "Failed to connect to bus".
- `curl 127.0.0.1:9333`: connection refused.
- `/run/user/1000` does not exist inside.
- `fetch --out /home/you/zz-sandbox-escape.html`: refused by the daemon, no file, and recorded on the run.
- `env -u MAGICTODO_JOB ... goto https://www.chase.com`: REFUSED, naming job `zz-sbx-browser`.

Tests: `tests/test_sandbox.py` (mask, settings, daemon start, keeper) and beancount
`automation/test_webdrive_daemon.py`.

## Fax jobs (MTD-oqe1wc, 2026-11-19)

A `fax` job is a sandboxed browser job like `chrome9333` (socket mask, webdrive kept up). What changed:

- **fax.py goes through webdrive** (`~/.claude/skills/fax/fax.py`): every browser step is a webdrive call
  (`open`, `eval`, `upload`, `click`, `text`, `snap`, `close`) in a tab named `fax-<tag>`, never CDP `:9333`.
- **webdrive `upload NAME TARGET --file F`** (beancount `automation/webdrive.py`): puts files into a file
  input as bytes, so Chrome never reads a path. For a sandboxed caller the daemon reads each `--file` itself,
  as the caller sees it (`webdrive_daemon.read_in_root`):
  - It walks the path from `/proc/<pid>/root` one component at a time with `O_NOFOLLOW`, resolving each
    symlink inside the caller's root (like openat2's `RESOLVE_IN_ROOT`).
  - A plain read of `/proc/<pid>/root/<path>` would not do: an absolute symlink the job plants there resolves
    against the daemon's own `/`, so it could point at a file the sandbox hides.
  - A hidden file comes out missing (hidden folder) or not a regular file (`/dev/null` bind) and is refused.
    Files over 25 MB are refused.
  - The bytes it read are all `upload` uses (`_call.uploads`); a client cannot send its own.
- **`fax` implies `gmail`** (`sandbox.IMPLIED_USES`): `confirm` and `wait` read FaxZero's emails. So a fax job
  can read the Gmail token, the same accepted exposure as a gmail job, and appends to the gmail guard log.
- **The fax log moved** to `~/.local/state/magic-todo/faxes.jsonl` (`sandbox.FAX_LOG`, `outbox.FAX_LOG`). It was
  in the private data dir, where a sandboxed job cannot write. It is bind-mounted writable for fax jobs. No log
  existed yet, so nothing was moved.
- `sandbox.UNSANDBOXABLE` is empty now; the mechanism stays for the next use that needs it.

### How it was proven (2026-11-19, haiku, `todo job run`, temp data dir)

A `ZZ test` job, `zz-sbx-fax` (`--uses fax --sandbox on`, retired afterwards), was run from this code. Its run note
was `sandboxed (browser: socket mask, webdrive up)`. Nothing was submitted.

These worked from inside:
- `fax.py fill` to 555-555-0100: the form was filled and the PDF attached. The job read the captcha image and
  got the form screenshot.
- `upload` of a copy of the PDF in `$TMPDIR`.
- `fax.py close`.
- `gmail search`.
- The fax log was writable (checked, not written).

These were refused:
- `upload --file ~/.ssh/known_hosts`: refused.
- `upload --file $TMPDIR/k.pdf`, a symlink to `~/.ssh/known_hosts`: refused. The walk resolved it inside the
  sandbox, where `~/.ssh` is hidden.
- `upload --file ~/.local/share/magic-todo/todo.db`: refused.
- The refused input stayed empty.
- `curl 127.0.0.1:9333` failed (rc 7).

The fill was also run unsandboxed first, and the form screenshot checked.

Tests: `test_fax_jobs_are_sandboxed_browser_jobs_with_gmail` in `tests/test_sandbox.py`; beancount
`automation/test_webdrive_daemon.py` (`read_in_root`, `read_uploads`, `--file` made absolute).

## Turning it on (MTD-qzt8at, 2026-11-19)

### The replay

`venv/bin/python bin/replay-restrictions.py --sandbox [--since DATE] [JOB ...]` replays each live managed
job's runs (their session transcripts, subagents included, found by the run's `session_id`) against
`magictodo/sandbox.py`'s own rules and lists what would have been refused: writes outside the writable
folders (Edit/Write, and Bash redirects, `tee`, `cp`/`mv`/`mkdir`/`touch`/`sed -i`, `sl commit`, `pb` writes,
resolved against the session's cwd), writes to `/tmp` outside `$TMPDIR`, the private list, `bin/todo`, the
desktop's hosts and ports, and the user bus. It is static and heuristic: heredoc bodies and long quoted text
are skipped so a mail body is not read as a command.

Run over 2026-11-10 to 11-19 (4-17 runs a job; lowes-return none):

| Job | Would be refused | Verdict |
|---|---|---|
| househunt, lowes-return | nothing | **on** |
| dental | a scratch mail body in `/tmp` | **on** (prompt note below) |
| insurance | scratch files in `/tmp` (4 runs) | **on** (prompt note below) |
| health-billing (browser) | `systemctl --user list-units` (fails, not counted as a refusal); pb/sl writes the replay placed in `clinicbill/watch`, probably a cwd-tracking slip | next, MTD-8ha0g4 |
| xray-records (browser) | a download into `/tmp` | next, MTD-8ha0g4 |
| dropped-balls | `bin/todo` list/edit/assign, its state file in `~/.local/share/magic-todo/jobs/`, `systemctl --user` | **stays off** (MTD-df5b9v) |
| orphans | `bin/todo-jobscan`, `~/.local/share/magic-todo/jobs/orphans.json`, `pb create` in other projects | **stays off** (MTD-df5b9v) |
| insync-fix | nothing in its one (test) run, but its prompt restarts Insync (`systemctl --user`), runs `insync status` (a unix socket) and reads `~/.config/Insync` | **stays off**: machine admin, a deliberate exception |

### Decisions

- **Sandboxed runs are told the rules** (`jobrun.sandbox_note`, in the prompt footer): write only in the
  job's folders and `$TMPDIR`, scratch files in `$TMPDIR` and never `/tmp/...`, `bin/todo` and the desktop's
  services are out of reach, schedule with `DUE:`, and don't retry a refusal. Every `/tmp` write the replay
  found would otherwise have been a refusal, and three trip the job.
- **The gmail guard's loop cap trips the job at once** (the known gap from MTD-ehf7n6). The guard's own
  `todo-job trip` cannot reach the registry from inside the sandbox, so the runner marks a refusal whose text
  has `REFUSED, NOT SENT: loop cap` (`runner.GUARD_TRIP_RE`) and `jobrun` pauses the job as tripped on one
  of those, sandboxed or not (an unsandboxed run's guard already paused it; the pause keeps the first stamp).
  Other refusals still need three.
- **Exceptions**: dropped-balls and orphans exist to change magic-todo's own state, insync-fix to administer
  Insync. All three stay unsandboxed. The acceptance row ("each live job runs a week enforced") is read as
  each live job **except these documented exceptions**.
  MTD-df5b9v (2026-11-19) took the recommended default: **leave them as exceptions** unless a guard incident says
  otherwise. Each carries its reason in the registry (`todo job set NAME --sandbox-exception "..."`), shown as
  `sandbox: off by design: ...` in `todo job show` and `not sandboxed, by design (...)` in the app's Jobs section,
  so "not sandboxed" never reads as an oversight. The options weighed, for whoever reopens it: a narrow channel
  (`TODO:` lines in the final message that the runner applies, like `DUE:`) for dropped-balls' list edits; the
  state files moved into each job's own folder; orphans' writes limited to each project's `.pebble`. Not built:
  both jobs exist to change magic-todo's own state, the replay found nothing they do outside that, and neither
  contacts anyone (dropped-balls reads Gmail through the guard). Reopen if a guard trip or a bad edit shows one
  of them going beyond its purpose.
- **One job at a time, a week each**: the four above were turned on together because the replay found
  nothing they need beyond `$TMPDIR`; the week is watched in MTD-qb2oxo (2026-11-26). No live sandboxed run
  of them was forced (each would mail someone); the mechanism was proven with the `ZZ test` jobs above.
