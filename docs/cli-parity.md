# CLI parity with the app

Alex, 2026-11-15: "anything I can do in the GUI I want to be able to do in the CLI, and I want all
code to flow through the shared logic layer architecturally if possible." Planned under MTD-ffi2wc;
the build tickets are listed at the end.

## Decision

Three layers, and every front end (HTTP routes, `bin/todo`, pollers, the dispatcher) calls the
middle one:

1. **Primitives**, unchanged: `ops.py` (one task event per call, inside an open `Txn`), `store.py`.
   Pollers that already hold a transaction (keepsync, dispatch, capture) keep calling these.
2. **Actions and views**, the shared layer. Each one is a single thing a person does from any
   front end. It takes plain values the way a person gives them: task names (id or title
   fragment), date words, intervals, `None` to clear. It resolves names, parses, validates, runs
   one transaction and returns `(data, events)`. `data` is exactly the JSON body the API sends.
   - tasks, writes: **new `magictodo/actions.py`**: `add`, `edit` (the PATCH field vocabulary is the
     only edit interface), `complete`, `undo`, `snooze`, `unsnooze`, `archive`, `unarchive`, `move`
     (parent/before/after/last/list), `unorder`, `revert`, `capture`, plus the composite edits that
     only the app's `web2/src/data/store.tsx` knows today: `answer` (handBack), `run_again`, `set_model`.
   - tasks, reads: **`views.py`** gains `list_rows`, `task_detail`, `summary` (with `glance`,
     already there).
   - Claude runs: **new `magictodo/runs.py`**, moved out of `runs_api.py`: `run_view`,
     `list_runs`, `activity`, `job_activity`, `reply` (including unarchiving), `mark_seen`, `stop`,
     and a `follow(store, cursor)` generator that both the SSE route and `todo activity --follow` use.
   - settings and usage: `settings_view` moves from `server.py` into `dispatch.py`, next to
     `config`/`save_settings`; `usage.state` is already shared.
   - areas that already have their shared object: `pebble.Pebble` (view, refresh, save_settings,
     answer, unanswer), `jobs`/`jobpause` and `jobs_api.build`, `outbox.build`, `history.rows`,
     `chat.create`, `attachments`, `artifacts` (gains `remove(store, aid)` and `drive_url(store, a)`),
     `metrics`.
3. **Front ends, thin wrappers.** A route converts the body or query into arguments, calls one
   action or view, and maps the result to a response (ETag, `X-Todo-Event`). A `cmd_*` converts
   argv into the same arguments (the only CLI-specific step is that the word `none` means
   `None`), calls the same function, and prints either a text line or, with `--json`, the same
   `data` the route returns.

Rules that come out of this:

- **Errors are typed once.** `model.py` gets `NotFound(TodoError)` and `Conflict(TodoError)`. An
  ambiguous name is a `Conflict` that carries its candidates. The server maps the classes to HTTP
  status codes (TodoError 400, NotFound 404, Conflict 409) in one exception handler, so
  `server.find`, `due_value` and the per-module `call`/`_job` try-blocks are no longer needed. The
  CLI keeps printing `todo: <message>` and exits 1.
- **The CLI runs in-process, not over HTTP.** It works when the server is down, and it is the
  same code anyway. `--source` still says who made the change.
- **`todo X --json` prints what the matching route returns.** `todo list --json` gains
  `context` and `artifacts`; `todo show --json` becomes the union of what the CLI and the API
  return today. Scripts parsing the old JSON: grep the repo and the skills
  (`~/.claude/skills/todo/`) when changing a shape.
- **No logic in the app that the CLI can't reach.** A composite action the app builds from
  several PATCH fields (hand back an answer, run again, set model) becomes one action with its own
  route, and the app calls that route.
- **Every `/api` route is either covered or listed as app-only.** A test reads `app.routes` and
  checks each one against a table in `tests/test_parity.py`. Adding a route without a CLI command
  then fails the test. App-only routes: `/login`, `POST /api/metrics` (the app's own screen-view
  telemetry), `/api/tasks/{name}/file` and `/api/artifacts/{aid}/file` (they serve bytes; the CLI
  prints the path), and the offline outbox's `X-Todo-Op` dedup (it is a header, not a route).

## Inventory and gaps

"Logic" is where the work is done today. **inline** means the work happens inside the route body
(or the `cmd_*` function), not in a shared function. **dup** means the route and the CLI each have
their own copy.

### Tasks

| App action (route) | CLI today | Logic today | Gap / move |
|---|---|---|---|
| list (`GET /api/tasks`) | `todo list` | `views.select/tree`; row shape inline in both | `views.list_rows`; JSON lacks context, artifacts |
| task page (`GET /api/tasks/{name}`) | `todo show` | inline in both, different shapes (dup) | `views.task_detail` |
| completion log (`GET .../log`) | `todo log` | `ops.completions` | none |
| summary for HA (`GET /api/summary`) | none | inline in server | `views.summary`; **`todo summary`** |
| agenda (`GET /api/agenda`) | none | none | `agenda.agenda`; **`todo agenda`** |
| refs: state and link (`GET /api/refs`, `GET /api/refs/{ref:path}`, `PUT /api/refs/{ref:path}`) | none | none | `refs.*`; **`todo hidden`**, **`todo link REF`**, **`todo hide REF`** / **`todo unhide REF`** (PUT with `hidden` true / false) |
| saved views (`/api/views`) | none | none | `savedviews.*`; **`todo view list\|show\|save\|pin\|reset\|rm`** |
| a view's items (`GET /api/views/{name}/items`) | `todo view show NAME --items` | `engine.items` (shared) | the app keeps its own engine.ts (offline); `tests/cases/engine.json` keeps the two equal |
| widgets/watch (`GET /api/glance`) | none | `views.glance`; Ask-Alex count inline | **`todo glance`** |
| add (`POST /api/tasks`) | `todo add` | parsing dup; `--blocked-by` CLI-only, `id` API-only | `actions.add` takes both |
| capture bar, HA (`POST /api/capture`, `/api/say`) | none | arg checks inline in `do_capture`, then `capture.capture` | `actions.capture`; **`todo capture TEXT`** |
| edit (`PATCH /api/tasks/{name}`) | `todo edit`, `block`, `unblock` | ~50 lines dup (tags, blockers, repeat, notes) | `actions.edit(changes)`; CLI flags map onto the PATCH keys |
| done (`.../done`, `at`, `expect_due`) | `todo done [--at]` | inline in both | `actions.complete`; CLI takes several tasks (app's completeMany) |
| undo, snooze, unsnooze, archive, unarchive | same names | thin, small dup | actions; several tasks per call (snoozeMany, archiveMany) |
| move / drag (`.../move`), sort by due (`/api/unorder`) | `todo move`, `todo unorder` | dup | `actions.move`, `actions.unorder` |
| History screen (`GET /api/history`) | none | `history.rows` | **`todo history [--mine] [-n N] [--before ID] [-f QUERY]`** |
| undo an event (`POST /api/events/{eid}/revert`) | `todo revert` | `ops.revert_event`; 404/409 mapping inline | typed errors |
| answer Claude's question (handBack) | none | **app only** (store.tsx: add_note + assign claude + drop needs-alex tag) | `actions.answer`, route `POST .../answer`; reached through `todo reply` |
| run again (runAgain) | none | **app only** (undo + reassign) | `actions.run_again`, route; **`todo again TASK`** |
| set model (setModel: a `model:X` tag) | `todo edit --tag/--untag` by hand | **app only** | `actions.set_model`, route; **`todo model TASK M\|none`** |
| priority, add subtask | `todo edit --priority`, `todo add --parent` | covered | none |

### Claude runs and chats

| App action (route) | CLI today | Logic today | Gap / move |
|---|---|---|---|
| Claude tab (`GET /api/runs`) | `todo-dispatch status` (last 10, text) | inline in runs_api | `runs.list_runs`; **`todo runs [--task T] [-n N] [--current]`** |
| watch a task's job (`GET .../activity`, `/api/events` SSE) | none | inline in runs_api | `runs.activity`, `runs.follow`; **`todo activity TASK [--follow]`** |
| job activity (`GET /api/jobs/{name}/activity`) | `todo job show` (runs, no steps) | inline in runs_api | `runs.job_activity`; **`todo job activity NAME`** |
| reply (`POST .../reply`) | none | `dispatch.queue_reply` + unarchive inline | `runs.reply`; **`todo reply TASK TEXT`** (no session: `actions.answer`, as the app does) |
| mark read/unread, all read (`.../seen`, `.../unseen`) | none | `store.set_seen` + view inline | `runs.mark_seen`; **`todo read TASK [--unread]`, `todo read --all`** (`todo seen` is the old name) |
| stop (`.../stop`) | none | `dispatch.stop` + view inline | `runs.stop`; **`todo stop TASK`** |
| start a chat (`POST /api/chats`) | none | checks inline, then `chat.create` | **`todo chat TEXT [--about T] [--cwd DIR] [--incognito]`**; erase: `DELETE /api/chats/<id>` → `todo chat --erase ID`; keep time: `--keep MINUTES` at creation, `PATCH /api/chats/<id>` → `todo chat --set-keep ID MINUTES|leave`; replies through `todo reply` |
| search chats (`GET /api/chats/search`) | none | `chatsearch.search` / `chatsearch.ask` | **`todo chat --search WORDS [--ai]`** |
| run's files (`GET .../file`) | none | inline | app-only bytes; `todo activity` lists the paths |

### Attachments and artifacts

| App action (route) | CLI today | Logic today | Gap / move |
|---|---|---|---|
| attach (`POST .../attachments`) | `todo attach` | `attachments.receive` / `add_file` | none |
| remove (`DELETE /api/attachments/{aid}`) | `todo artifact rm` | inline in both, slightly different | `artifacts.remove(store, aid)` |
| open in Drive (`GET /api/artifacts/{aid}/drive`) | none | inline | `artifacts.drive_url`; **`todo artifact url ID`** |
| artifact file (`GET /api/artifacts/{aid}/file`) | `todo artifact list` shows the path | | app-only bytes |

### Settings, usage, jobs, outbox, Pebble

| App action (route) | CLI today | Logic today | Gap / move |
|---|---|---|---|
| Settings screen (`GET/PUT /api/settings`) | none | `settings_view` inline in server; `dispatch.save_settings` | `dispatch.settings_view`; **`todo settings [KEY=VALUE ...]`** |
| usage (`GET /api/usage`) | none | `usage.state` | **`todo usage`** |
| jobs overview (`GET /api/jobs`) | `todo job list` (registry only) | `jobs_api.build` | `todo job list --json` returns `build()`; text adds the problems and deps |
| pause/resume all, pause/resume/retry one | `todo job pause/resume [--all]`, `todo job retry` | `jobpause`, `jobs` | none |
| Outbox (`GET /api/outbox`) | none | `outbox.build` | **`todo outbox [-n N]`** |
| Pebble view, refresh (`GET /api/pebble`, `POST .../refresh`) | none (`pb` per folder) | `pebble.Pebble` | **`todo ticket list [PROJECT] [--asks] [--cached]`, `todo ticket show ID`** |
| answer / unanswer an Ask Alex (`POST /api/pebble/{p}/{t}/answer`, `/unanswer`) | none | `Pebble.answer/unanswer` | **`todo ticket answer ID TEXT\|--default`, `todo ticket unanswer ID`** |
| file a bug report / idea (`POST /api/pebble/report`) | none | `Pebble.file` | **`todo ticket file TEXT [--project] [--idea] [--screenshot FILE]`** |
| Pebble folders (`PUT /api/pebble/settings`) | none | `Pebble.save_settings` | **`todo ticket folders [--extra D] [--hide D]`** |
| metrics report (`GET /api/metrics`) | `todo metrics` | `metrics.*` | none |

Pebble goes under `todo ticket ...` (like `todo job ...`), not as top-level `answer`, so that
`answer` cannot be confused with answering a Claude task's question (`todo reply`). The
backed-out `magictodo/ticketcli.py` (commit 8c5c9219d209) already wraps `pebble.Pebble`; reuse it
and rename its commands.

## Build tickets

Refactors first. Each refactor ships with tests that call the route and the CLI on the same input
and compare the results. Each CLI ticket is blocked by its refactor and updates README "Commands".

1. MTD-sep41m Refactor: typed errors + `actions.py` for task writes (add, edit, move, unorder, done, undo,
   snooze, archive, revert, capture). **Done 2026-11-15.** The API is in `magictodo/actions.py`'s
   docstring and README "Code"; `tests/test_actions.py` runs each write through the route and the CLI and
   compares. Left for later tickets: `server.ApiError` is still raised by `pebble.py` and `runs_api.py`
   (and `jobs_api._job` maps errors by message); `todo unorder --json` still prints the bare group, not
   the route's `{"tasks": ...}` (tests/test_core.py reads a list). For a new task field (e.g. `estimate`),
   add it to `actions.ADD_FIELDS`/`EDIT_FIELDS` and the CLI's flag mapping, not to a route.
2. MTD-qu9jaz Refactor: composite app edits into actions + routes (answer, run again, set model); app calls them. After 1.
3. MTD-oyql9l Refactor: task reads into `views.py` (list_rows, task_detail, summary); `--json` = API body. After 1.
   **Done 2026-11-15.** `todo list --json` is now the route's `{version, today, tasks}` (was a bare array; `nl.py`
   and `tests/` updated; `web2/scripts/shots.py` still reads the old array); `todo show --json` is the union. The
   route also takes `not_tag`. `views.ask_count(pebble)` is the Ask-Alex count. `todo summary`/`glance` are MTD-nzd42b.
4. MTD-yismvs Refactor: `runs.py` out of `runs_api.py` (runs, activity, reply, seen, stop, follow). After 1.
5. MTD-fwvcqa Refactor: settings_view into dispatch; `artifacts.remove` / `drive_url`. After 1.
   **Done 2026-11-15.** `dispatch.settings_view(store)`; `artifacts.remove(store, aid)` (route `DELETE /api/attachments/{id}`
   and `todo artifact rm` both; returns `{removed, moved_to}`) and `artifacts.drive_url(store, a)` (raises NotFound).
6. MTD-nzd42b CLI: task gaps (capture, summary, glance, history, several tasks per done/snooze/archive). After 1, 3.
   **Done 2026-11-15.** `magictodo/cli_tasks.py` (tests/test_cli_tasks.py). `done/snooze/archive/unarchive` take several
   tasks (`--json`: a list for several, the one body for one); `snooze` takes `--until` (the older trailing day still works).
   `nlguard` counts tasks named toward its archive cap, and allows `summary/glance/history` and `capture`.
7. MTD-aj56nu CLI: Claude runs and chats (runs, activity --follow, reply, seen, stop, again, model, chat,
   job activity). After 2, 4. **Done 2026-11-15.** `magictodo/cli_runs.py` (tests/test_cli_runs.py); `chat.start` / `chat.erase`
   and `runs.mark_all_seen` are the shared functions behind `todo chat` and `todo seen --all`. `todo reply` continues the
   session when there is one, else `actions.answer`.
8. MTD-a4mm8r CLI: `todo ticket ...` (Pebble), from 8c5c9219d209. No refactor needed.
9. MTD-68gizl CLI: settings, usage, outbox, job list overview, artifact url. After 5.
   **Done 2026-11-15.** `magictodo/cli_admin.py` (tests/test_cli_admin.py). `todo job list --json` is now `jobs_api.build`
   (was a bare list; `--all` adds a `retired` key). conftest points `MAGICTODO_DISPATCH_CONFIG` at a temp file.
10. MTD-nz708z Parity guard: `tests/test_parity.py` over `app.routes`, plus a CLAUDE.md rule. After 6-9.
   **Done 2026-11-15. Parity reached.** Every `/api` route is mapped to a `todo` command (whose `--help` is run) or listed
   app-only; the `GAPS` table is empty. A route without a row, or a row without a route, fails the test.
