# State doc per project

Ticket MTD-eo2dia (2026-11-19), from `docs/design-declutter.md` section 5. The front page that shows it
is MTD-r2d57p. Code: `magictodo/projstate.py`.

## What it is

One short markdown doc per project, written for Alex, not for Claude (CLAUDE.md stays Claude's doc).
It always has four sections, in this order:

- **Works now**: what he can use today, said as features, not files.
- **Changed lately**: the newest changes first, each dated, with the todo task or ticket id; at most 6.
- **In flight**: what Claude is running or has queued, and how many tickets are left.
- **Waits on Alex**: the Ask Alex tickets, and anything else only he can do.

It is asked to stay under 40 lines. Anything over 60 lines is cut off.

## Where it lives

The database, table `project_state` (migration 22), has one row per project's main copy (its repo root):
`body`, `updated_at`, `run` and `task` (the job whose result the last refresh folded in), `node` (the
main copy's commit at that refresh), `cost`, `pending` (jobs that ended since), and `error` / `error_at`
for the last failed try. It is exported with the rest of `data/` to `data/states.json`.

It is not a file in the repo. A file would need a commit after every job, and parallel shares would
conflict over it (`docs/parallel-jobs.md`).

## When it refreshes

- **Parallel projects**: the dispatcher queues a refresh when it lands a share's commits on the main
  copy (`dispatch.land_shares`, status `landed`). The queued job carries the landed commit lines and the
  run's result.
- **Every other Claude task or registered job**: the runner queues one when the run ends
  (`runner.run` / `run_reply` call `projstate.after_run`), but only when the main copy has commits the
  last refresh did not see, or the project has no State yet. Chats, incognito runs, scratch folders and
  folders outside a project (a Sapling repo with a CLAUDE.md or `.pebble`) are skipped. Share runs are
  skipped here because their landing queues them.
- **By hand**: `todo state PROJECT --refresh` runs it in the foreground. `POST /api/projects/{name}/state`
  queues it and starts a worker in the background.

A queue adds the job to `pending` (the newest 8 are kept) and starts a detached worker,
`python -m magictodo.projstate ROOT`. Workers are only started for the live store, never for tests or
temp stores. The worker:

1. Takes the project's lock (`~/.local/share/magic-todo/locks/<key>.state`, non-blocking). If another
   refresh holds it, the worker leaves at once. The holder looks at `pending` again before it lets go,
   so a job queued meanwhile is never lost. This keeps it to one refresh per project at a time.
2. Asks `quota.managed_hold()` (out of usage, or the 90% weekly reserve). If it is held, it records
   `error = "held: ..."` and keeps the jobs.
3. Makes one `claude -p` call (`route.ask`: sonnet, no tools, one turn, an empty folder; metrics kind
   `state`). The call gets the old State, each pending job's title, result and landed commits, the new
   commit messages since `node` (or the latest 15 for a first State), the ticket counts plus in-progress,
   Ask Alex and next-open titles (from the server's cached Pebble index), the Claude tasks in flight
   there, and the start of the project's CLAUDE.md.
4. Stores the new body, clears the jobs it folded in, and keeps any that arrived during the call for
   another round.

A failed or held try keeps its jobs. The dispatcher's poll (`projstate.due`) starts a new worker for
any project with jobs waiting once `RETRY_MIN` (30 min) has passed since the failure. The same check
covers a worker that crashed. The worker's log is `~/.local/share/magic-todo/projstate.log`.

## Reading it

- `todo state` lists every project that has a row: when it was written, jobs waiting, the last error.
- `todo state PROJECT [--json]` (GET `/api/projects/{name}/state`) shows one. PROJECT is a path
  fragment (`magic-todo`), a path under life/, or a folder inside the project.

Both show `refreshing` (a worker holds the lock), `pending` (a count) and `error`.

## In the app (MTD-r2d57p)

`web2/src/components/ProjectFront.tsx`. The project page (`#/claude?project=<key>`) opens on:

1. **State**: the body in the one Markdown viewer (Open full once it is long), "written <when>", and a
   Rewrite button (POST `.../state`; the page polls every 5 s until the worker is done). No State yet says
   so. A failed last try gets one quiet line; the error itself is behind Details.
2. **Right now**: the running jobs with their time and steps, the queued ones (two named, then a count) and
   the Ask Alex tickets (opening in the detail frame), live from GET `/api/projects/{name}`.
3. **Details**, closed: the ETA, the longest chain, queued and blocked tickets, the project's docs, and
   where the State came from (when, cost, the task, jobs waiting, the full last error).

Then the find line, the Give to Claude box, and the project's jobs and tickets as before. On the Projects
screen a tapped project opens on the same State, with Details and an "Open project page" link. Shot:
`docs/design-v2/project-page-*.png`.

Decisions (MVP rule):
- **"Right now", not "In flight".** The State has its own "In flight" heading, written when it was last
  rewritten; the live list under it needed a different name so the two don't read as a repeat.
- **The State leads, above the find line and the usage line.** The page is reached through the
  `project:` filter, so the find line shows that filter; it moved below the front so the State is the first
  thing on screen.
- **Docs moved behind Details on the Projects screen.** They were in the opened row; the row now opens on
  the State. One tap more to reach them.
- **Rewrite by hand is on the page.** It is one sonnet call (a few cents) through `quota.managed_hold`.

## Decisions (made without Alex, per the MVP rule)

- **Model: sonnet.** The ticket said so. A State is about 40 lines and has to keep the old doc's facts
  straight, which haiku tends to blur. The cost is a few cents per landing.
- **Non-parallel runs refresh only on new commits.** Research tasks and chats in a project folder
  don't change what works, so they don't use up a call. Ticket and task counts are live on the front
  page anyway (MTD-r2d57p's "In flight").
- **Quota: `managed_hold` only, not the runaway caps.** This is one small call per landing, the same
  rule the backlog judge and chat naming follow.
- **The API refresh is asynchronous** (202 plus the current view), because a sonnet call can take a
  minute. The CLI refresh is synchronous, because it is used by hand.
