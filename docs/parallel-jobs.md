# Several Claude jobs in one project at once

Design for MTD-1873u6 (todo zbv7, 2026-11-13). Written 2026-11-18. Build tickets are listed at the end.

## The problem, measured

`_poll_locked` in `magictodo/dispatch.py` allows one non-chat run per working folder (`busy_dirs`).
Over 2026-11-04 to 2026-11-18, **65 of 356 runs (18%)** started right after another run in the same folder
ended, and had waited from creation: median 27 min, p90 4.6 h, about 100 h in all (an upper bound: some of that
wait had other causes). By folder: magic-todo 35, noisedose 10, piano 7, dense-face 5, billing 3, others 1 each.
Many of the waiting tasks are questions ("status of X?") that only read.

## Decision

**(a) A separate working copy per extra job, for Sapling repos that opt in.** The first job in a project
still runs in the project's own folder in Drive, exactly as today. A second (third...) job runs in its own
working copy outside Drive, and its commits are landed back on the main copy when it ends.

Options not taken:
- **(b) a per-folder concurrency number, sharing one working copy.** Rejected: `sl status`/`sl commit` would see
  the other job's half-made edits, two builds would write one `web2/dist`, and a test run would see the other
  job's half-edited files. "Commit only your own files" keeps commits clean but not builds or tests.
- **(c) let read-only jobs share the folder.** Not needed once (a) exists: a share takes about 1 s for magic-todo
  (697 files, 36 MB), so questions go to a share like any other job. (c) would also need a classifier that is
  sometimes wrong, and a "read-only" session still has full permissions.
  *Revisited 2026-11-27 (todo mt9v): taken after all, for the folders shares don't reach (repos not opted in,
  non-repo folders, subtasks behind a running parent), with deny rules and a `needs-write` way out. See
  `docs/concurrency.md`.*

Folders that are not Sapling repos (scratch `work/<task>`, plain project folders) keep one job per folder.

## How a working copy is made: `sl share`

Local `sl clone` of these revlog repos fails in Sapling 0.2.20250521 (`failed to open .../store/gitdir`). The
`share` extension works (tested 2026-11-18): `sl --config extensions.share= share -q <main> <dest>`. A share has
its own working copy and dirstate but the same commit store (`.sl/sharedpath` points at the main `.sl`), so:
- a commit made in the share exists in the main repo at once; nothing is pushed or pulled;
- landing is a rebase in the share plus a fast-forward `sl goto` in the main copy.

Tested flow (temp repos): job commits in share B while main A gets another commit and an uncommitted edit to an
unrelated file. `sl rebase -d <A's .>` in B, then `sl goto <B's .>` in A: A ends on the job's commit with its
uncommitted edit kept. When A has an uncommitted edit to a file the job's commit also changes, `sl goto` aborts
(`1 conflicting file changes`) and touches nothing: safe to retry later.

Where: `~/.local/share/magic-todo/shares/<project>/<task id>/` (`<project>` = the repo root relative to `life/`,
`/` replaced by `-`, e.g. `personal-magic-todo`). Outside Drive, so Insync never syncs it. One share per task,
kept across its runs and replies, because Claude's transcript (and so `--resume`) is keyed on the working folder.
A run's cwd is the share plus the same subfolder the task named (a task in `beancount/importers` runs in
`<share>/importers`).

## Opt-in: `.todo-parallel.json` at the repo root

A small JSON file (JSON, not TOML: the venv is Python 3.10, no `tomllib`), committed with the project, so
whoever knows the project decides:

```json
{
  "max": 3,
  "links": ["venv", "web2/node_modules"],
  "copies": [],
  "after_land": "",
  "env": {"MTD_WEB2_BUILD": "~/.local/share/magic-todo/web2-build-{task}",
          "MTD_ANDROID_BUILD": "~/.local/share/magic-todo/android-build-{task}"}
}
```

- `max`: jobs at once in this project, main copy included (default 2).
- `links`: untracked things the share symlinks from the main copy; `copies`: untracked files copied instead
  (e.g. `local.properties`).
- `after_land`: optional shell command run in the main copy after a land (e.g. a deploy).
- `env`: extra environment for runs in a share; `{share}`, `{task}` and `~` expand.
- `built` (MTD-0ftmgt): committed build output, `[{output, inputs, cmd, env}]`. magic-todo:
  `{"output": "web2/dist/", "inputs": ["web2/"], "cmd": "web2/run build", "env": {"MTD_WEB2_BUILD":
  "~/.local/share/magic-todo/web2-build-land"}}`. See Landing, step 2.
- `land_timeout` (MTD-qnvq1a): seconds the landing's rebase may take (default 120). The rebase fires the main
  copy's commit hooks on every rebased commit (see "What a share run gets"); a project whose hook can be slow
  (beancount's Rust gate) sets more. Past it the rebase is stopped (its whole process group) and the session
  is asked to rebase itself. The poll waits meanwhile, so keep it short (beancount: 300).

**Opted in** (2026-11-27, MTD-qnvq1a): magic-todo (3), music/piano, finance/ledger/beancount (why each link:
its `docs/parallel-shares.md`), personal/life-timeline (`.venv`, `work`), learning/themotte (PYTHONPATH to the
share's `src/` and `analysis/`, `THEMOTTE_DATA_ROOT` at the main copy's untracked `data/`), devtools/booksync
(PYTHONPATH to the share's `py/`, `local.properties` copied, collector restarted after a land touching
`py/booksync/`). Checklist for the next one: what is untracked but needed (`sl status -i`: venvs,
node_modules, secrets, data); a venv outside Drive that is an editable install of the main copy (then
PYTHONPATH the share's source first); data found relative to the code (point it at the main copy); commit
hooks in `.sl/config` and what env they need in another checkout; services run from the main copy
(`after_land`); and never a shared build dir that two checkouts compile into (cargo aliases units by relative
path, RENT-24vj9d).

No file: the project keeps one job at a time (today's behavior). This is also "the switch" MTD-qvq3ds asks for:
a folder "allows parallel runs" when its repo root has `.todo-parallel.json` with `max >= 2`.

## Dispatch changes (`dispatch.py`)

- The busy key is the **repo root** (`sl root` of the cwd, cached), not the cwd: two tasks in one repo's
  subfolders no longer run together unnoticed (the beancount case in `docs/throughput-bottlenecks.md`). Non-repo
  folders keep the cwd as key.
- A candidate whose root is busy: if the root has `.todo-parallel.json` and fewer than `max` runs of this root are
  going (main + shares), it starts in a share; else it waits as today. `wait_reasons` says
  "Project busy: N of max jobs running" instead of "Same folder".
- Never to a share: tasks tagged `needs-phone`/`needs-watch` (installs must come from the main copy and the
  devices are shared; they keep waiting for the main folder) and chats (already exempt, they never hold a folder).
- The run record gains `share: <path>` and `root: <main root>`. Replies and resumes of that run use the share.
  Before a reply resumes in a share that has already landed, the share is moved to the main copy's current
  commit (`sl goto`, clean share) so the follow-up sees the latest code.

## What a share run gets (`magictodo/share.py`, `runner.start_unit` env)

- `links` symlinked and `copies` copied from the main copy (venv: imports still come from the share's cwd, so
  tests run the share's code).
- A `pb` shim first on `PATH` that runs the real `pb` in the main copy. Tickets live in one append-only
  `.pebble/issues.jsonl`; letting each share write its own copy would conflict on every land. With the shim, every
  job reads and writes the live tickets, as jobs in the main folder do today, and `.pebble/` changes are
  committed from the main copy (by the next job there, or by the land step, see below).
  It goes to the main copy only when called from inside one of the project's shares (`pwd -P` under
  `shares/<project>/`); from any other folder (a test's temp project, another project) it runs `pb` where it
  was called (MTD-c1napy). It used to cd to main for every call, so every test run in a share wrote its
  fixture tickets into the real `.pebble` (about 1,300 on 2026-11-19, soft-deleted; MTD-z0tqz9);
  `tests/conftest.py` still drops it from `PATH` (and finds `life/devtools/pebble-fake` through
  `MAGICTODO_MAIN`), belt and braces.
- The main copy's repo config: the share's `.sl/config` starts with `%include <main>/.sl/config`. A share
  has its own config, so before MTD-qnvq1a the main copy's commit hooks (beancount's house_model_fire gate)
  never ran in a share. The landing's rebase runs with the share's `env` too, since the hooks fire on
  rebased commits.
- `pb` from a subfolder of the share runs in the same subfolder of the main copy (the main copy's root if it
  does not exist there), so a nested `.pebble` (beancount's `house_model_fire/`) is found. The shim never
  execs another project's shim found on `PATH`.
- Claude's per-folder memory: `~/.claude/projects/<share key>/memory` symlinked to the main copy's memory dir.
- Env from `[env]` (build output dirs per task, so two builds never write one dir), plus `MAGICTODO_MAIN=<main>`.
- A prompt paragraph (in `runner`'s prompt, only for share runs): "You are in a separate working copy of
  <project> at <share>; the main copy is <main>. Edit, test and commit here; do not edit the main copy. Do not
  restart live services or install on devices: your commits are landed on the main copy when you finish
  (`after_land` deploys, if the project has one). If your work needs a device install, say so in the final
  message." `bin/todo` stays the main copy's absolute path, as now.

## Landing (`share.land`, called when a share run finishes, and retried by the poll)

Under a per-project lock (`flock ~/.local/share/magic-todo/locks/<project>.land`):
1. Nothing to land (the share's commits are all ancestors of main's `.`): done.
2. In the share: `sl rebase -d <main .>` (only the job's draft commits). A conflict: `sl rebase --abort`, and
   queue an automatic reply to the same session: "Your commits conflict with the main copy (files: ...). Rebase
   onto <hash> and resolve; for built files (web2/dist) rebuild instead of merging." The land is tried again when
   that reply ends.
   **Built output** (`built`, MTD-0ftmgt): two jobs that change `web2/src` always conflict in `web2/dist`
   (`app.js`, `app.css`, `sw.js`, `build.json`), and todo yhtg bounced 4 times in a row on that alone. So when
   main's new commits and the job's both touch a `built` entry (its `output` or `inputs`), the land: takes
   main's side of any conflict that is only in that `output` (`sl resolve -t internal:local`, then
   `rebase --continue`, per stopped commit); after the rebase runs `cmd` in the share (leftovers still shelved,
   `env` and the entry's own `env` set; `{task}` expands) and amends the changed output into the job's last
   commit, so the landed `dist` is built from both sides' sources even when the rebase itself was clean. A
   conflict in any other file still aborts and goes back to the session as above. A build that fails on the
   merged sources (say they no longer type-check) leaves the rebased commits in the share and asks the session
   to fix the sources ("rebuilding the built files ... failed: <output tail>"). The land result lists
   `rebuilt`. The build runs inside the poll, so a poll that rebuilds takes about 10 to 60 s longer; magic-todo
   builds in its own `web2-build-land` dir (lands are serialized by the lock, so that dir never has two users).
3. Still under the lock, check main's `.` has not moved (else back to 2), then in main `sl goto <share .>`. That is
   a fast-forward only. If it aborts on conflicting uncommitted files in the main copy (Alex's or the main job's
   edits), nothing changed: the run is marked "landing waits: <files> have uncommitted changes in the main copy"
   and the poll retries every few minutes; after 24 h the task gets a needs-alex note naming the files.
4. After a land: run `after_land` if set; add a step to the run ("Landed 2 commits on main: <hashes>"). The app
   shows it in the job's steps like any other step.
- Uncommitted leftovers in a share are never landed or deleted; the run's final note says the share still has
  them.
- `.pebble/`: never changed in a share (the shim). The land step does not commit the main copy's `.pebble/`;
  that keeps the existing rule (commit `.pebble/` with the work it records) with the main-folder jobs.

## Cleanup (`rotate.py`)

A share is deleted (regenerable: its commits are in the shared store) when its task is done or archived for 7
days, it has no unlanded commits and `sl status` is clean. Otherwise `todo-rotate` reports it, as it reports
`work/` folders now.

## Other collisions, and what handles each

| What | Handled by |
|---|---|
| The working copy | one share per extra job; land is fast-forward only |
| Build output (`web2-build`, `android-build`, gradle `build/`) | per-task `[env]` dirs; gradle `build/` is inside the share already |
| Phone / watch over adb | `needs-phone`/`needs-watch` tasks never go to a share; the shared adb lock stays |
| Live services (`magic-todo.service`, practice server) | share runs don't restart them; `after_land` deploys landed code |
| `.pebble/issues.jsonl` | `pb` shim writes the main copy's file |
| Test servers on fixed ports | per project, when it opts in (ticket below): random ports or a lock |
| RAM (gradle 2.2 GB, emulator 2.7 GB) | `max = 2` for Android/Wear projects |
| Backlog worker's one ticket per project | `backlog.py` may start up to the project's `max` |

## Built (todo ykvn, 2026-11-18)

Tickets 1, 2, 5 and magic-todo's part of 4 are built: `magictodo/share.py`, the placement in `dispatch.py`
(`place`, `holders`, `reply_wait`, `land_shares`), `backlog_judge` `max_at_once`, `bin/after-land`,
magic-todo's `.todo-parallel.json` (max 3). Differences from the design above:
- Landing runs in every dispatcher poll (`land_shares`, outside the state lock) for share runs that ended in
  the last 7 days; no separate trigger when a run ends. The poll comes within 2 minutes (or at once on a
  state change via `todo-dispatch.path`).
- A share with uncommitted leftovers is still landed: they are shelved for the rebase and unshelved after.
- The conflict reply is queued like one of Alex's replies, its text starting "(From the dispatcher, not Alex.)".
- The share's `PYTHONPATH` is the share (the runner's is the main copy), so its tests import its own code.
  A `PYTHONPATH` in the config's `env` replaces it for claude only (carried to the runner as
  `MTD_SHARE_PYTHONPATH`, so the runner still imports magic-todo; MTD-qnvq1a).
- web2: `web2/dist` is inside each share's working copy, so no per-task build env is needed for it; magic-todo's
  `env` sets only `MTD_ANDROID_BUILD` per task. Vite's cache in the linked `web2/node_modules` is shared (risk
  accepted: `vite build` barely uses it).
- Found in the live test: the run's own runner (`python -m magictodo.dispatch _run`) starts in the main copy,
  not the share (`-m` puts the working folder first on `sys.path`, so it imported the share's magictodo and
  missed the run); `bin/todo` puts its own copy first for the same reason; the `pb` shim looks for the real
  `pb` on `RUN_PATH` (the dispatcher's PATH has none, and a shim calling `pb` looped on itself).
  Before that fix landed, real tasks s4v6, d6er, fj7m and rqw5 started in shares at 18:16-18:19 and died 5 times
  each with `KeyError: <id>@new` (the share's code took `MAGICTODO_DATA=<main>/data` for a non-live dir and opened
  `<main>/data/todo.db`). No death after 18:27. `test_a_real_run_in_a_share_finds_its_run_and_finishes` runs the
  real runner process with the folder and environment launch() gives systemd (`runner.unit_env`) and a share whose
  `magictodo/` refuses to import. `todo again` now also restarts an open task still assigned to claude whose run
  gave up (it unassigns first, in a change of its own, so the dispatcher sees a new assignment).
  Chat 6dbs: a run dying before claude starts is now a launch fault (README "Launch faults"): no attempt,
  backoff, one alert for the dispatcher, so a share bug like this one can't burn a job's attempts again.
Opted in 2026-11-18 (MTD-akk44u, todo s21p), each its own commit: `devtools/wear/noisedose` and
`devtools/wear/dense-face` (max 2, `local.properties` copied, noisedose links `tools/.venv`; checked: a share
configures with `./gradlew projects`), `music/piano` (max 2, links `venv` and `app/node_modules`, `recordings/`
deliberately not shared, as in its own `agent_clone.sh`; `after_land` runs its idle-safe
`scripts/restart_service.sh` when `midipractice/`, `app/` or `scripts/` changed). Found doing it:
- A linked `venv` showed as `? venv` in every share (an ignore rule `venv/` matches only directories), so a
  bare `sl addremove` would commit the link. `share.ensure` now writes `.sl/share-ignore` (links and copies)
  and names it in the share's `.sl/config` (`ui.ignore.share`).
- The dispatcher reads `.todo-parallel.json` from the main copy's working files, so an uncommitted file
  already counts: piano's second job (2gsq) went to a share before the opt-in was committed.
- piano's `check.py` in a share passed except two playback timing tests (5 ms tolerance) that fail at load
  average 31; more jobs at once means more load, so timing-tight tests will flake more.
Ticket 3 built 2026-11-19 (MTD-ii8tet, todo zdqc): `rotate.clean_shares`, daily in `todo-rotate`. Beyond the
Cleanup section: a task that is gone counts from the share's mtime; a share whose run is going or has a reply
queued stays; untracked files count as unclean (they may be the job's only copy of something), except the share's
own link or copy (shares made before `.sl/share-ignore` list `? venv`). It deletes the share folder only: the
`_bin` shim, the main copy's store and the Claude transcript dir under `~/.claude/projects/` stay, so a later
reply resumes in a remade share at the same path. On 2026-11-19 all 27 shares (1.1 GB) were under 7 days old;
with no age limit, 3 would have stayed (an open task, a running one, one untracked screenshot).

## Build tickets

Filed 2026-11-18 (MTD-qvq3ds, the coordinator's parallel split, waited on ticket 4; built 2026-11-19, `dispatch.split_parallel`):
1. MTD-hvj37s Core: `share.py` (make share, links, shim, memory link, env), repo-root busy key, overflow to a share in
   `_poll_locked`/`wait_reasons`, run record `share`, replies resume there, share prompt paragraph. Tests.
2. MTD-rqkkbq Landing: `share.land` with lock, rebase, conflict reply, fast-forward goto, waiting/retry, `after_land`, steps.
   Tests on temp repos.
3. MTD-ii8tet Cleanup of landed shares in `rotate.py`.
4. MTD-akk44u Opt in magic-todo (and check its tests can run twice at once), then noisedose, piano, dense-face.
5. MTD-xc6lu8 Backlog worker: up to the project's `max` tickets in flight for opted-in projects.
