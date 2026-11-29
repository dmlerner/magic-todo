# Concurrency: what runs at the same time, and where

Written 2026-11-27 for todo mt9v ("allow read-only subtasks to run when the folder is in use, or think more
generally about our concurrency model"). It describes the whole model as it stands and the read-only lane
added by mt9v. Code: `magictodo/dispatch.py` (`_poll_locked`, `place`, `take`), `magictodo/share.py`,
`magictodo/readonly.py`.

## The lanes

| Lane | What it holds | How many | Since |
|---|---|---|---|
| **Writer** | its working copy: the Sapling repo root, else the folder | one per working copy | v2 |
| **Share** | its own `sl share` copy of an opted-in repo (`.todo-parallel.json`) | repo's `max` (magic-todo 3) | ykvn, 2026-11-18 |
| **Read-only** | nothing: runs in the main folder beside the writer, file writes there refused | `readonly_per_folder` (2) per folder | mt9v, 2026-11-27 |
| **Chat** | nothing | any | k6q2 |
| **Device** (`needs-phone`/`needs-watch`) | the main folder only (never a share, never the read-only lane) | one per working copy | v2 |

On top of all of them: `max_parallel` sessions in all (3 by default) and the quota checks
(`magictodo/quota.py`). Read-only runs count toward `max_parallel` like any other run.

Ordering rules that sit across the lanes:
- **Subtask hold** (todo s66v): a subtask waits while its Claude parent is queued or running, because the
  parent usually works its own subtasks. Exception, new with mt9v: a subtask added *after* the parent's run
  started (Alex adding a question under a running job) that is read-only runs now in the read-only lane.
- **Replies** go back to the session that ran the task, in the same folder (or share).

## Why a read-only lane now

`docs/parallel-jobs.md` turned down option (c), "let read-only jobs share the folder", because shares would
cover it. That holds only for repos that opt in, and few do: since 2026-11-18, 4 repos have
`.todo-parallel.json` (magic-todo, piano, noisedose, dense-face), while the busiest folder of all,
`finance/ledger/beancount` (113 runs, house_model_fire), and life-timeline (47), themotte (43), booksync (30)
and others have no share setup. In those, a question still waits behind whatever job holds the folder, for
hours sometimes. A share also can't help a subtask held behind its own running parent. Scratch folders and
non-repo folders can never have shares.

The two objections from parallel-jobs.md are answered this way:
- *"A classifier that is sometimes wrong"*: it is only asked about a task that is actually waiting on a busy
  folder, it says no when unsure, and a wrong "yes" costs little: the run is refused file writes, and it ends
  with `STATUS: needs-write`, which puts it back in the queue as an ordinary job with what it found.
- *"A read-only session still has full permissions"*: it no longer does for files. See "How it is held to
  reading".

## Read-only lane

**Who qualifies**, in this order:
1. tag `writes`: never (no judge call);
2. tag `readonly`: always (no judge call);
3. otherwise one haiku call (`readonly.judge`, kind `coord-readonly` in metrics), made only when the task
   would otherwise wait on a busy folder (or is a released subtask, above). The verdict is kept per task
   version (`_seq`) in the dispatch state (`state["readonly"]`), so a task is judged once until it is edited.
   A failed call counts as "no" and is retried after 30 min (`JUDGE_RETRY_MIN`).

The judge's rule: read-only means the whole task can be done without creating, editing or deleting a file
in that folder and without committing there. Questions, status checks, research, reading code/logs/tickets,
drafting text in the final message, todo notes and subtasks, Pebble comments and new tickets, files in a
scratch folder elsewhere all count. Anything that says fix/add/build/change/deploy/restart/send/buy does not.

**How it runs**: in the folder the task named (main copy, not a share), beside the job holding it, with
`readonly`, `ro_root`, `scratch`, `readonly_why` on its run record. Its prompt gets a "Read-only run beside
another job" section: what it may not do, that uncommitted changes it sees are the other job's work in
progress, its scratch folder (`work/<id>`, or a /tmp folder when that would lie under the root), and the
way out. The app's Queued row says "Read-only, beside the folder's job: …" while it is placed and
"(checking whether it only reads)" while the judge is out.

**How it is held to reading**: the run gets `--settings` with Claude Code permission `deny` rules, which win
even under `bypassPermissions` (checked live with haiku on 2026-11-27):
- `Edit`, `Write`, `NotebookEdit` on anything under the slot root;
- `Bash(sl <cmd>:*)` for every sl subcommand that changes a working copy, the commit graph or a remote
  (`readonly.SL_WRITES`), and the same for git (`GIT_WRITES`). `status`, `log`, `diff`, `show` still work.

**The folder is read-only at the OS level too** (MTD-riuem8, 2026-11-27): the whole `claude -p` of a
read-only run's own turn runs in bubblewrap (`readonly.wrap`, prefixed by `runner.claude_cmd`):
`bwrap --dev-bind / / --ro-bind ROOT ROOT --bind <each kept folder> ... --die-with-parent --`. Everything
outside the slot root is as usual (home, /tmp, the network); inside it only these stay writable, and only
the ones that exist and lie under the root: the repo metadata `.sl`/`.hg`/`.git` (Sapling takes lock files
even for `sl status`/`sl log`: with `.sl` read-only both abort, tested), each `.pebble/` from the run's folder
up to the root (pb uses the nearest), Drive `data/` (the todo export), the database dir, the state dir,
the scratch folder, `~/.claude` and the temp dir. So a redirect, `sed -i` or a script writing into the folder
fails with `Read-only file system`. Checked live 2026-11-27 with haiku in the magic-todo main folder: Claude
Code's own check refused a plain `echo x > file` first, `python3 -c "open('f','w')"` got `Read-only file
system`, and `sl status`, `bin/todo list`, `todo add/done`, `pb show` and `pb comments add` all worked.
- **Not covered**: the VCS metadata stays writable, so a shell trick past the sl/git deny rules (say
  `bash -c 'sl commit'`) could still commit; working files can't change, and the prompt and deny rules
  are the guard there. Files outside the root (other projects, ~) are not protected: the lane is about
  the folder another job is changing.
- **Runs unwrapped (deny rules only), with the reason in the dispatcher log**: when unprivileged bwrap
  does not work here (`readonly.bwrap_works`, probed once per process), or when the root holds the home
  folder (a task in `~`: ~/.claude.json and every cache would turn read-only).
- Inside bwrap a run has its own user namespace: `sudo` and group-only devices (docker) don't work. A
  read-only run shouldn't need them; if one does, it ends `needs-write`.
- `todo settings readonly_sandbox=off` drops the wrapper (deny rules stay).

**The way out**: a run that finds it must change files ends with `STATUS: needs-write <what>`
(`runner.parse_result` adds "Needs to write: …" to the result). Dispatch (`requeue_write`) sets the run to
`interrupted` with `write_needed`, uses no attempt, and it waits for the folder like any writer. When it
gets the folder it resumes the same session with normal permissions and a note ("This run was read-only …
You now hold the folder"). If it lands in a share instead (an opted-in repo), it starts fresh there,
because `--resume` is keyed on the folder, and its prompt carries "What a read-only run of this task
already found". A `needs-write` from an ordinary run (one that was never read-only) is treated as a hand
back to Alex, like `needs-alex`.

**Replies** to a read-only run make it an ordinary writer: Alex answering is usually "go ahead and do it".
The reply waits for the folder like any writer.

**Project State** (`projstate.py`) is not rewritten after a read-only run: it changed nothing.

## Settings

- `todo settings readonly_lane=off`: the kill switch. Nothing is judged and nothing runs beside a writer;
  tag `readonly` is then ignored too.
- `todo settings readonly_per_folder=N` (1-4, default 2): read-only runs beside one folder's job.
- `todo settings readonly_sandbox=off`: run them without the bubblewrap wrapper (default on, MTD-riuem8).

## Decisions made for mt9v (no Alex input asked, per the MVP rule)

- **Lazy judging.** A judge call only for a task that is contending for a folder: most tasks never need
  one, so the lane costs a few haiku calls a day.
- **Main folder, not a share,** for read-only runs: reading the live copy is what a question wants
  (including the other job's uncommitted work, which the prompt labels as such), it is instant, and it
  needs no landing.
- **Cap 2 per folder.** Enough for "two questions while a big job runs"; each still counts toward
  `max_parallel`.
- **Deny rules over a sandbox** for the MVP: they are Claude Code's own mechanism, already used by
  `todo-nl`, and keep `todo`/`pb` working. The bwrap follow-up is filed.
- **No new API route or app control.** Tags `readonly` and `writes` are ordinary tags (the app, the CLI
  and voice can already set them); the settings are ordinary dispatch settings.

## Recommendations

- **Opt more busy repos into shares** (`.todo-parallel.json`): done 2026-11-27 (MTD-qnvq1a) for
  `finance/ledger/beancount` (113 runs since 2026-11-18, more than magic-todo), life-timeline, themotte and
  booksync, each `max 2`; their choices and a checklist for the next repo: `docs/parallel-jobs.md`
  "Opted in". Shares remain the right answer for two *writers* in one project; the read-only lane only
  covers jobs that read.
- Tag a task `readonly` when you know it only asks a question; it then skips the judge entirely.
