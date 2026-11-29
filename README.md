# Magic to-do

Alex's to-do list: a local task store with completion-based recurrence, a `todo` CLI,
a JSON API server with live events, a web app (`web2/`), capture (typed, spoken or added in Keep, saved as typed),
a Google Keep mirror, and tasks assigned to Claude, run live by `todo-dispatch`.
Design: `docs/design-v2.md` (v2, the current system) and `docs/plan.md` (v1 reasoning). What was checked end to end: `docs/acceptance.md`. Open work: `pb ready -P`.

## Setup

```sh
python3 -m venv venv && venv/bin/pip install -r requirements.txt
venv/bin/python -m pytest          # always runs against a temp data dir; 8 at once (pytest.ini), 35 to 45 s. `-n 0` runs them one at a time. Pebble tests use the stand-in pb (below); `MAGICTODO_TEST_REAL_PB=1` makes them all use the real one
venv/bin/pip install -r requirements-dev.txt   # optional: Playwright, for the browser tests in tests/test_web.py
```

`bin/todo` runs `magictodo.cli` in `venv/`; symlink it onto your PATH if you like.

Any Claude session can use the list through the `todo` skill (`~/.claude/skills/todo/SKILL.md`,
versioned in that directory's own Sapling repo). Keep it in step when commands change.

## Data

The single source of truth is a SQLite database, `~/.local/share/magic-todo/todo.db` (WAL; outside
Drive, because a live SQLite file in a synced folder risks corruption). See **Database** below.
After every change it is exported to `data/` (in Drive):

- `data/tasks.json`: current state, `{"version": 1, "tasks": [...]}`.
- `data/events.jsonl`: one line per change: `id`, `time`, `source`, `op`
  (add, done, undo, snooze, unsnooze, edit, move, archive, unarchive, revert; `refine`, and a
  `group` key on changes, only in events from before 2026-11-12, when Claude still tidied captures),
  `task`, and `changes` (`{task_id: {field: [old, new]}}`). It is also the completion
  history, and it is what `undo` reverses. A `revert` event lists
  the event ids it reversed in `reverts` (they then count as undone, like `undo`'s `undoes`). A
  `revert` undoes a single event (`todo revert ID`, `POST /api/events/{id}/revert`: the app's Undo
  after a drag, a move or "sort by due"); its `skipped` lists fields left alone because they changed since.
- `data/todo-backup.db`: a copy of the database (Claude runs too, but the `steps` table left empty and the copy
  vacuumed: ~30 MB instead of ~100, MTD-qm4a31; the daily snapshot copy has the steps), made with the SQLite backup API.
  Not remade per change (Insync re-uploaded it whole each time: ~130 GB/day, MTD-jfuy25):
  `systemd/todo-backup.timer` runs `bin/todo-snapshot --db` hourly, which copies it only when the database
  changed since the last copy (`.export.json` `backup` holds the db file stamp of that copy). So it can be up to
  an hour behind the JSON files; a missing copy is made by the next change. The JSON exports are rewritten
  only when their bytes changed.
- These are exports: editing them changes nothing (an edited `events.jsonl` is rewritten whole on the next change).
- `MAGICTODO_DATA=/some/dir` uses another data dir (tests do this); any dir other than the live `data/`
  keeps its own database at `DIR/todo.db`, and a new one there imports `DIR/tasks.json` + `events.jsonl`.
  `MAGICTODO_TODAY=YYYY-MM-DD` pretends it is another day.
- Every writer goes through `magictodo.store.Store.transaction(source)`: `BEGIN IMMEDIATE` (SQLite's
  write lock), load, change, write the changed tasks and the events, `COMMIT`, then export.
  So the CLI, the server and the pollers can all write at once safely. The live server exports from a
  background thread instead (`Store.defer_exports`, MTD-pw99pi): a write answers right after `COMMIT`,
  a burst of writes shares one export half a second later, and `data/` lags the database by about that.
  Each Store keeps per-row parse caches (a row's task JSON and its `tasks.json` chunk, keyed by the row's
  raw values), and the export reads only the events after the last one exported, so an unchanged row
  costs a lookup: a transaction's load went from ~0.4 s to ~0.15 s and an export from ~0.6 s to ~0.1 s
  with 5,400 tasks. Sources: `cli web keep nl claude ha housekeeper`
  (and `test`). The CLI uses `--source X` or `MAGICTODO_SOURCE`, default `cli`.
- Nothing is ever deleted. `archive` hides a task and its subtasks; `unarchive` brings them back.

Task fields: `id` (4 base32 chars), `title`, `notes`, `parent`, `list`, `tags`, `due`
(`YYYY-MM-DD` or `YYYY-MM-DDTHH:MM`), `hide_until`, `repeat` (`{"every": "3w", "from":
"completion"|"due"}`), `status` (`open`/`done`), `created`, `completed` (last completion),
`archived`, `assignee` (`null` or `claude`), `assignee_cwd`, `assignee_result`, `capture` (`null`, or
where a captured task came from: see **Capture**), `position` (`null`, or a number: the
hand order among its siblings; see **Order**), `priority` (`null`, `high` = Important, or `low` = Someday).

## Order

Siblings (a task's subtasks, or the top-level tasks of one list) are shown in **hand order** first,
then by priority (`high` first, `low` last), then by due date, then oldest first (`model.sort_key`; the CLI tree, the API and the app all use it).
A task gets a `position` only when it is placed by hand: dragged in the app, Ctrl+arrows,
"Move to…", or `todo move X --before Y / --after Y / --last`. `ops.place` puts it between its new
neighbours (one task changes); when the group had no order yet, or there is no room, the whole group
is numbered 1, 2, 3… in the order it was shown, so placing one task never shuffles the others. Tasks
added later have no position and go after the ordered ones. Moving a task to another parent (or
another list, at the top level) drops its position. `todo unorder X` / `--list L` ("sort by due" in
the app) clears a group's positions: back to due-date order. `todo-dispatch` starts `high`-priority
jobs before older normal ones.

**Fun and responsibilities** (todo 8kmp). Two separate axes, both on the top-level task (its
subtasks go with it): *importance* is `priority` (Important / normal / Someday, above), and the one
*category* is the tag `fun`: tinkering, toy programming and tooling projects, curiosity research,
play. Anything without it is a responsibility (chores, house, health, money, people, admin). There is
no second tag and no category per project on purpose. Lists stay what they are, places and people
(`house`, `housekeeper`, `coffee`), not categories. Fun is usually Someday, but not always (a toy can be
urgent to Alex, and a dull chore can be Someday). Nothing tags new tasks: `#fun` in the app's Tags
row or `todo edit X --tag fun`. Filter: the Tasks chips, `#fun` in the sidebar, `todo list --tag
fun` / `--not-tag fun`. Backfill and the calls made: `docs/fun-backfill-2026-11-15.md`.

**Upkeep** (todo xfrt). The tag `upkeep` marks small recurring maintenance that keeps a thing
working: coffee maker parts, smoke/CO alarms, appliance filters and descaling, water heater, dryer vent. It
is a visibility switch, not a second category: upkeep is a responsibility. Upkeep (and its subtasks)
is left out of the default lists: the To-do Keep note, `/api/summary` (Home Assistant), `/api/glance`
(widget, watch) and Ready, all through `views.alexs_due` / `views.ready`; summary and glance carry
only an `upkeep` count. On Today it is one folded line at the end, **Upkeep · N due**, that opens in
place (overdue and due today only; the week strip leaves it out too). An upkeep task marked Important
still shows in Important. Tasks, `#upkeep` and `todo list --tag upkeep` show all of it. Cleaning
chores (vacuum, mop, fridge, fish tank, towels) are not upkeep. Tagged 2026-11-16: the 6 coffee maker tasks,
smoke/CO alarms, dishwasher filter, dryer vent, descaling, water heater, HVAC filter, RO/DI filter,
washer cleaning cycle.

**Chores** (todo k030, 2026-11-21). The tag `chore` marks household chores: fighting entropy around
the house, needed about once a month or more often (laundry, toilets, towels, vacuuming, the fridge, the
weekly coffee maker wash), not programming and not rare upkeep (water heater, smoke alarms). Alex keeps these in
his head, so the app hides them by default: while Settings > Lists > **Show chores** is off (`show_chores`
in `GET/PUT /api/settings`, `todo settings show_chores=on|off`, default off, saved on the server so every
device agrees) a `chore` task and its subtasks are left out of every list screen, Today (and its badge
and week strip) and the calendar. A filter that names `#chore` still lists them, and search still finds
them. The rule is `Ctx`'s `hideChores` in `web2/src/lib/query.ts` (`matches`), and `todayGroups` in
`web2/src/data/selectors.ts`. Only the app hides them: the CLI, Keep (the housekeeper note), Home
Assistant and the watch glance are unchanged. Tagged 2026-11-21: the open repeating tasks in `house`,
`housekeeper` and `coffee` that repeat monthly or more often (18); every 3 months or rarer was left alone.
Nothing tags new tasks: add `#chore` in the app's Tags row or `todo edit X --tag chore`.

**Show subtasks** (todo 49fc, 2026-11-26). One switch for the whole app, not per screen: **Hide subtasks** /
**Show subtasks** in every screen's ⋯ menu, and Settings > Lists > **Show subtasks** (`show_subtasks` in
`GET/PUT /api/settings`, `todo settings show_subtasks=on|off`, default on, saved on the server so every device
agrees). While it is off, a task with a parent is left out of every list screen, Today (and its badge and week
strip) and the calendar; its parent still shows its `n/m` subtask count, and the task's own page still lists them.
Kept anyway: a subtask tagged `needs-alex` (it waits on him), and any subtask while a search is typed (words or a
regex) or the filter names subtasks (`-is:top`, `under:X`). The rule is `Ctx`'s `hideSubtasks` in
`web2/src/lib/query.ts` (`matches`) and `todayGroups` in `web2/src/data/selectors.ts`. Only the app hides them.

**Sorting a screen** (todo 7y9a): every list screen in the app (Today, Ready, Tasks and its
lists, Blocked, Claude, Search, a task's subtasks) has a sort button: default order, due date, date
created, date modified, date completed, title, priority or Claude usage. Pick a field again to
flip ascending/descending. Rows without the field (no due date, not done) go last; ties keep the
default order. The choice is kept per screen on each device (localStorage `mtd.sort.<screen>`;
`web2/src/lib/sort.ts`) and only changes what is shown: while a screen is sorted, dragging and
Ctrl+arrows are off there. "Date modified" is the task's last event; "Claude usage" is the
API-equivalent dollars of its runs and its subtasks' runs, shown on a row when it is at least a cent.
History has no sort: its rows are events, newest first.

## Recurrence

Completing a repeating task never leaves it done. The completion is logged, and then:

- `from: completion` (default): next due = completion date + interval. Toilets every 3w,
  due 11-01, done 11-15 → next due 12-06, not 11-22.
- `from: due` (`--from-due`): next due = old due + interval, stepped forward until it is after today.

The task reopens, its subtasks are unticked, and `hide_until` is set to the new due date, so it
stays out of `list` and `list --due` until then. A time of day on the due is kept. A repeating
task added without `--due` is due today; the clock starts when it is first done. The same holds when an
undated task is made to repeat (`edit X --every 3w`).

Changing the interval of a `from: completion` task that has been done before reschedules it from
that last completion, as if the new interval had applied all along: toilets every 3w, done 11-09
(due 11-30), then `edit toilets --every 2w` → due 11-23. `hide_until` moves with it, but never to
before today, so a new interval that has already run out shows the task as due now. Nothing moves
if the same edit also sets `--due`, if the task has never been done, or for `from: due`. The CLI,
the API (`PATCH`) and the web editor all go through this rule.

Completing a task that doesn't repeat also completes its open subtasks. `undo` puts back exactly
what that completion changed.

## Dependencies

`blocked_by` on a task holds the ids of tasks to finish first (design and reasons: `docs/dependencies.md`).
A blocker counts while it is open and not archived; a task is **blocked** while it or an ancestor has
one. Completing a task removes it from every `blocked_by` in the same event (so a repeating blocker,
which reopens, still releases what waited, and `undo` puts the dependency back). A loop or a task
waiting on itself is refused. A blocked task is off Alex's due lists (Keep, HA summary), and a
blocked Claude task does not start (the Claude tab says what it waits on) until its blocker is done.
The app has **Ready** and **Blocked** screens (`g r`, `g b`), a lock on blocked rows, and "Blocked by"
on the task page ("…" menu or the palette: Blocked by…). API: `PATCH /api/tasks/{id}` with
`blocked_by`, `add_blocked_by` or `remove_blocked_by`.

## Commands

Every command takes `--json` (before or after the command name). With `--json`, errors are printed
as `{"error": ..., "candidates": [...]}` and the exit code is 1.

A task is named by its id or by a case-insensitive fragment of its title. An exact title match
wins over a fragment. If a name matches more than one task, that is an error that lists the
candidates with their ids. `done` prefers open tasks and `undo` prefers done ones when that settles it.
Archived tasks are only found by id.

Dates (`--due`, `--at`, `--hide-until`): `2026-11-20`, `2026-11-20T17:00`, `"2026-11-20 17:00"`,
`today`, `tomorrow`, `yesterday`, `+3d`, `+2w`, `+1m`, weekday names (`fri`, `friday`: the next one,
counting today), each optionally followed by ` HH:MM`. Intervals (`--every`): `3d`, `3w`, `2m`, `1y`,
`"3 weeks"`, `weekly`.

| Command | What it does |
|---|---|
| `todo add TITLE [--parent X] [--list L] [--due D] [--every 3w] [--from-due] [--tag T]... [--notes N] [--assign claude] [--cwd DIR] [--priority important\|someday]` | Add a task; prints `added <id>  ...`, then `  link: <app>/#/i/task/<id>` (its permalink) on a second line. `--priority` takes the app's words (important, normal, someday) or the stored ones (high, low, none). A subtask inherits its parent's list. `--priority high` marks it Important, `low` Someday (see **Order**). Run from a chat's session, `--assign claude` makes the chat hear when it finishes (`--no-notify-chat` opts out, `--notify-chat CHAT` names one; see **Chats**). |
| `todo list` | Open tasks as a tree with ids, without hidden ones (or ones under a hidden or done parent). |
| `todo list --due` | Only tasks due today or overdue. A due subtask whose parent isn't due shows as `(in Parent)`. |
| `todo list --all` | Everything, including done, hidden and archived tasks. |
| `todo list -f QUERY` (`--filter`) | A filter in the one language (`list:house due:<2w`, `#fun is:ready`, `who:claude is:hidden`; table in docs/design-calendar-filters.md 6.2 and the todo skill). It narrows the default (open, not hidden); a status (`is:`) or `who:` word replaces that base, so `-f is:hidden` and `-f is:done` work. A `list:`/`project:` value with a slash is a folder and covers its subtree: `list:life/house` is every task working anywhere under life/house, plus tasks whose list is a project inside it (todo 84aj). Combines with the flags below. |
| `todo list [--list L] [--tag T] [--not-tag T] [--assigned claude]` | Filters; these combine with the above. `--not-tag T` leaves out tasks tagged T and their subtasks (`--tag fun` / `--not-tag fun`: see **Fun and responsibilities**). |
| `todo show X` | One task: fields, its permalink (`  link: ...`, second line), notes, Claude result, last 10 completions, chats about it (`  chat: <id>  <title>  (last said ...)`, newest first; not incognito, archived or hidden), subtasks. |
| `todo done X [Y ...] [--at DATE] [--took 20m]` | Complete them (a repeating task is rescheduled). `--at` = the day it was really done. Several tasks = the app's complete-many; `--json` is a list for several, the one task body for one. A failure stops there; what was done is listed on stderr. |
| `todo undo X` | Reverse its most recent completion that hasn't already been undone. |
| `todo snooze X [Y ...] [--until UNTIL]` | "Snooze": hide them (and their subtasks) until UNTIL without completing it. The due date stays, so it comes back late, and a repeating task is still rescheduled from when it is really done. UNTIL: `tomorrow` (default), a weekday (`sat`: the next one after today), `weekend` (next Saturday), `next week` (next Monday), `3d`/`+3d`/`2w`, `2026-11-20`; it must be after today. The older `todo snooze X UNTIL` still works (a last word that is a day is the day). |
| `todo unsnooze X` | Undo its last snooze (puts the old hide date back). |
| `todo edit X [--title T] [add's flags] [--untag T] [--add-note LINE] [--hide-until D] [--from-completion] [--result TEXT]` | Change fields. `--due/--every/--list/--assign/--priority none` clears. `--tag` adds and `--untag` removes. `--notes` replaces the notes and `--add-note` appends a line. `--parent none` moves it to the top. |
| `todo block X --on Y [--on Z]` / `todo unblock X [--on Y]` | X waits until Y is done (see **Dependencies**). `unblock` with no `--on` clears them all. `todo add ... --blocked-by Y` does it at once. |
| `todo ready` | What Alex can do now: active leaves not waiting on anything, minus Claude's and the housekeeper's. |
| `todo blocked` | What waits: on another task (with what it waits on), and for a later day (snoozed). |
| `todo move X --parent Y` / `--top [--list L]` | Re-parent (refuses to put a task under its own subtask). |
| `todo move X --before Y` / `--after Y` | Put it just above / below Y, under Y's parent (at the top level: in Y's list), in hand order (see **Order**). |
| `todo move X --last [--list L]` | The end of its siblings in hand order (with `--list`: of that list's top level). |
| `todo unorder X` / `todo unorder --list L` | Drop the hand order of X's subtasks / of a list's top level (no `--list`: the Inbox). |
| `todo revert EVENT` | Undo one event by its id (`events.jsonl`): each field goes back unless it changed since. |
| `todo archive X [Y ...]` / `todo unarchive X [Y ...]` | Archive (there is no delete) or bring them back. |
| `todo capture TEXT... [--parent X] [--list L] [--due D] [--claude [--cwd DIR]] [--priority important\|someday]` | The capture bar: saves the words as a task at once, exactly as typed (`actions.capture`, `POST /api/capture`); `--json` is the task. |
| `todo agenda [--from DAY] [--to DAY] [-f Q] [--view NAME] [--projected] [--done] [--events]` | What `GET /api/agenda` returns: what sits on each day (default today through six days on), by the day rule of `docs/design-calendar-filters.md` section 3 (`magictodo/agenda.py`, cases in `tests/cases/agenda.json`, format at the top of `agenda.py`). `--done` adds completions per day from the event log; `--projected` adds the later occurrences of repeating tasks (`kind: projected`, `recur.occurrences`: a `from: completion` chore is projected as if ticked on its day, or today when overdue, then one interval after each; a `from: due` task as its stored due plus 1, 2, 3 intervals that fall after today; at most 12 months ahead; also from a task whose own day is outside the range). More cases in `tests/cases/agenda_projected.json`. `--events` adds his Google Calendar's events per day (`· 09:00 Title` lines; JSON `days[].events`), read-only, see "Calendar events". |
| `todo view list` / `todo view show NAME [--items [-q FILTER] [--group G] [--section SLUG]]` / `todo view pin NAME [--unpin] [--position N]` / `todo view reset NAME` / `todo view save NAME [QUERY] [--slug S] [--key K] [--icon I] [--group G] [--header H] [--badge B] [--sections JSON] [--position N] [--layout list\|week\|month] [--sort FIELD] [--pin\|--unpin]` / `todo view rm NAME` | Saved views (`magictodo/savedviews.py`, design 6.5): a name, a filter, a layout, a sort, pinned or not. Table `saved_views`, exported to `data/views.json`; `save` makes the view or changes only the fields given. `--sort` is the order the app opens the view in: due, created, modified, completed, title, priority or cost, ascending, or descending with a `-` in front (`--sort=-created`, newest first); empty is the screen's own order. **Views are records** (design 4.1, UI 3): besides the five fields, a slug (`#/slug`; every view has one: `save` makes it from the name and keeps it after, migration 27 gave the older ones theirs, design-panes F6), a chord key, an icon, sections (`[{name, query, cap}]`, cap 0 = none), a group (list, status, due, who, priority, tag, day), a header, a badge and a built-in flag. The nine built-ins (`magictodo/builtin_views.py`: Today, Tasks, Claude, Chats, Calendar, Ready, Blocked, Recently added, History) are in the same table (negative positions: first), seeded by migration 15, edited like any view, put back by `view reset`, never removed. The screens do not read the records yet (ports are UI 5 to UI 8); the app reads their `sort` as each screen's default and keeps them out of the chip row and sidebar. The sort, group, layout and section chosen on the spot live in the address (`?sort=-created&group=status&layout=month&section=needs-you`), not on the device; the old `mtd.sort.*` device values move into the built-in views once. Three of Alex's are made once when the table is created, to edit or remove: **This week** (`who:me`, week), **Upkeep ahead** (`#upkeep`, month), **Did this week** (`done:<7d who:me`, list). `--view NAME` (a unique prefix is enough) on `todo list` and `todo agenda` uses the view's filter; `-f` adds to it. `view show NAME --items` lists what the view shows now, section by section as the app draws it (the list engine in Python, `magictodo/engine.py`; `-q` narrows like typing in the filter bar, `--section SLUG` shows one section uncapped). |
| `todo voice WORDS...` | One spoken sentence as HA Assist's "Claude" agent sends it (`POST /api/voice`): HA's own matcher, else `claude -p` with `ha` and `todo`, as for a Keep Claude-list line; prints the answer (README "Voice commands"). Not for todo-nl or voice sessions (refused). |
| `todo hide REF...` / `todo unhide REF...` / `todo hidden` / `todo link REF` | Refs and Hide (`magictodo/refs.py`, `docs/design-panes.md`). A ref is `kind:id` (`task:ab12`, `ticket:mtd:MTD-7ln4cv`, `job:nightly-review`, `doc:mtd:docs/chat.md`, `view:today`, `pane:sidebar`); REF also takes a task id or title words, or a ticket id like `MTD-7ln4cv`. `hide` takes a task, ticket, job (any kind but `run`; in the app also a screen's section, `section:today/upkeep`, and a part of every detail of one kind, `part:task/notes`: the "⋯" on a section header or beside a part, long-press on touch) out of every list, count and badge until `unhide`: it stays open and due, a hidden Claude task still runs (the dispatcher never reads Hide), it still opens by link and is found with `is:hidden`; a hidden task waiting on Alex (or whose run failed) still shows in Needs you, triage and the glance. `hidden` lists what is hidden, `<ref>  <title>  <when>` (`--json`: `GET /api/refs?hidden=1`). `link` prints the permalink `<app>/#/i/<kind>/<id>` (`--json`: `GET /api/refs/REF`). Server pushes link by permalink too (a Claude task's push opens `#/i/task/<id>`, the quota pause `#/i/view/claude`; the weekly review's is a search, so it keeps `#/all?q=...`), and a permalink in Markdown (bare `#/i/...` or this app's full URL, port 8445) opens in the app; ids the app links in Markdown carry it as their address. `--scope phone\|tablet\|desktop` on hide/unhide is for app chrome (default every device). Hiding or unhiding a task on every device also writes a `hide` / `unhide` event (Panes F5): History lists it ("Hidden" / "Unhidden", its button Unhide / Hide) and its Undo (`POST /api/events/{id}/revert`, the app's `u` / Ctrl+Z) flips it back unless it has been flipped again since (then `skipped` names `hidden`); a revert writes only the `revert` event. Other kinds and scoped rows are not in the log (it is the tasks' log). Table `ref_state` (migration 25), exported to `data/refs.json`. |
| `todo summary` / `todo glance [--view NAME]` | What `GET /api/summary` (Home Assistant) and `GET /api/glance[?view=NAME]` (widgets, watch) return: due counts and titles; due list, jobs needing Alex, running/queued, unread, Ask Alex count (from the app's cached Pebble view); with `--view`, that saved view's rows. |
| `todo history [--by me\|claude] [--mine] [-n N] [--before ID] [-f QUERY]` | The History screen's event log, newest first (`history.rows`); `--before` pages; `--by me` (or `--mine`) = changes by Alex's own hands, `--by claude` = everything else; `-f` finds over the whole log (as `q` below) and says how many match in all. Each row has `verb` and `by`. |
| `todo search WORDS [-n 20]` | Past work (`magictodo/pastwork.py`, todo 3rkw, `docs/past-work.md`): every task, open, done or archived (not chats), whose title, notes, Claude result or named files match all the words (or one `/regex/`); each with its folder (project or scratch), its files and the start of its result. Every dispatched session is told to run it before research or an errand. |
| `todo files [-n 50]` | Every deliverable Claude named with an ARTIFACT line, across tasks and jobs, newest first (the Files view; `GET /api/artifacts`). Attachments are not listed. |
| `todo log X` | Completion history. |
| `todo runs [--task T] [-n N] [--current]` | The app's Claude tab: recent Claude runs, newest first (`runs.list_runs`; `--json` = `GET /api/runs`). `--current` also lists the latest run of every open task older than the newest N. |
| `todo activity TASK [--after STEP] [--follow]` | The task's watch page: its runs, replies, result, files they produced, artifacts and steps (`runs.activity`). `--follow` keeps printing new steps live (`runs.follow`, the same stream as `/api/events`) until Ctrl-C; with `--json`, one JSON object per line. |
| `todo job activity NAME` | A registered job's runs and steps (`runs.job_activity`, `GET /api/jobs/NAME/activity`). |
| `todo reply TASK TEXT... [--attach FILE...] [--quote TEXT]` | Answer a Claude task (`--attach`: files sent with the message, a chat's message files; `--quote`: the passage it is about, put quoted above the words, as the app's "Chat about this" on selected text does in a chat that has started, docs/design-panes.md F10). With a session to continue it queues a reply on it (`runs.reply`, like the app's reply box; an archived task comes back). A task with no session (never run, or handed back) gets the answer as a note and goes back to Claude (`actions.answer`, the app's answer box). |
| `todo read TASK [--unread]` / `todo read --all` | Mark read: the task's newest finished Claude run read (or unread); `--all` marks every unread one. `todo seen` is the old name, kept as an alias. |
| `todo brief TASK [--all] [--json]` | Claude's result as the app draws it (`brief.py`, docs/design-skimmable-output.md): the gist, the parts for you, next and changed in full, every other part one folded heading line; `--all` prints those too. With no result yet, Claude's newest note entry. |
| `todo stop TASK` | Stop the task's running Claude job (`runs.stop`; error when nothing is running). |
| `todo again TASK` | Run a finished Claude job again: undo its completion, give it back to Claude (`actions.run_again`). Also restarts an open task still assigned to Claude whose run gave up (handed back, failed, stopped). |
| `todo model TASK MODEL\|none` | The model a Claude task runs on (its `model:X` tag; `none` = the default) (`actions.set_model`). |
| `todo chat TEXT... [--about T | --ticket ID | --view NAME] [--quote TEXT] [--cwd DIR] [--incognito [--keep MINUTES]] [--attach FILE...]` / `todo chat --set-keep ID MINUTES|leave` / `todo chat --erase ID` | Start a chat with Claude (`chat.start`, `POST /api/chats`; a chat about a job forks its session, `--ticket` is about a Pebble ticket: docs/chat.md "From a reply box"; `--view` is about a saved view, its filter and the items it shows, as the app's `Shift+C` on a list does; `--quote` names the passage it is about, as the app's Chat on a part of a result or on selected text does; `--attach` sends files with the first message, docs/chat.md "Files"); follow and answer it with `todo activity ID --follow` and `todo reply ID TEXT`. `--keep` keeps an incognito chat that many minutes idle (default: the app erases it when you leave it; the server's backup is 30 min idle); `--set-keep` changes that later; `--erase` ends and erases an incognito chat. |
| `todo chat --search WORDS [--ai \| --quick]` | Find chats, open and archived (`chatsearch.py`, `GET /api/chats/search`): every word anywhere in the conversation, title matches first, with a snippet; `--ai` has haiku read the newest 150 chats (not incognito ones) and name the matches with a reason; `--quick` is the app's Claude mode: haiku through a warm process (`warmclaude.py`) picks from one line per chat in about a second, ids only. |
| `todo chat --name CHAT\|all` | Title a chat with a short haiku description of what it is about (`chatname.py`; the dispatcher does it by itself after a chat's first turn, docs/chat.md "Names and projects"). One chat is named again even if it was; `all` names every open chat still titled with its first line. Incognito and renamed chats are left alone. |
| `todo chat --voice FILE [--to CHAT] [--about T]` | The watch walkie-talkie's way in (`voicechat.py`, `POST /api/chats/<id>/voice`, docs/watch-chat.md 3): the recording is transcribed by the warm Whisper worker (`bin/todo-whisper`, `todo-whisper.service`; a cold one-shot run when it is down) and sent as your message, a new chat (not routed, so it starts ~7 s sooner) or with `--to` a reply; the recording stays as the message's file and Claude is told it was spoken and will be heard (short spoken answers). Your file is copied, never moved. |
| `todo ticket list [PROJECT] [--asks] [--all] [--cached] [--hidden]` | The app's Pebble view (see **Pebble**): every project's `Ask Alex:` questions (with the recommended default), answers no session has picked up yet, then each project's open/in-progress/blocked counts. `PROJECT` (its key, the folder name) or `--all` lists the tickets themselves. Reads again only the projects whose `.pebble/` changed (a few seconds); `--cached` uses the app's last read and makes no pb call. Tickets and projects hidden with Hide (`todo hide ticket:KEY:ID`, `project:KEY`) are left out, as in the app, with a count at the foot (`left_out` in `--json`); `--hidden` lists them marked `[hidden]`. |
| `todo ticket show ID [--cached]` | One ticket of any project, case-insensitive id: description, recommended default, comments. |
| `todo ticket answer ID TEXT...` / `todo ticket answer ID --default` | Answer an `Ask Alex:` ticket exactly as the app does (comment `Alex (in the to-do app): ...`, ticket set open, so a job waiting on it fires). `--default` = the app's one-tap "Go with your recommended default". Not top-level `answer`: `todo reply` answers a Claude task. |
| `todo ticket file TEXT [--project KEY] [--folder DIR] [--idea] [--priority N] [--page P] [--screenshot FILE]` | File a bug report (or `--idea`) as a new ticket: in `--project`, else the project the current folder is in, else magic-todo (the app's Report button). Prints the new id. |
| `todo ticket unanswer ID` | Take back an answer no session has picked up yet (the app's Take back): blocked again. |
| `todo ticket refresh` | Rescan for projects and re-read the changed ones (the app's Rescan). |
| `todo ticket folders [--extra D] [--unextra D] [--hide D] [--unhide D]` | The Pebble Projects setting: folders added by hand (must hold `.pebble/`) and hidden ones; no flags shows it. `--hide D` is `todo hide project:KEY` by folder (both write the same `ref_state` row). |
| `todo backlog [status]` / `todo backlog tick [--dry-run]` / `todo backlog project DIR on\|off\|default` / `todo backlog compare [--split DATE] [--days N]` | The self-running Pebble backlog (see **Pebble backlog**): what it does now (`GET /api/backlog`); one pass (the `todo-backlog` timer's); work a project's tickets or not (`PUT /api/backlog/projects`); ticket runs before vs after a date: $ per closed ticket, close and retry rate, by model (CLI only: a measurement for todo zcm5, `docs/quota.md` "Backlog on Sonnet"). |
| `todo settings [KEY=VALUE ...]` | The app's Settings (`GET/PUT /api/settings`): `max_parallel`, `max_attempts`, `model` (`none` clears), `backlog` (on/review/off), `show_chores` (on/off: the app's Show chores, README "Chores"), `show_subtasks` (on/off: the app's Show subtasks, README "Show subtasks") and `backlog_per_day`, `backlog_parallel`, `backlog_review_days` with limits, what runs and waits now. Bad values print the limits and exit 1. |
| `todo usage` | The Claude plan's weekly usage and pace (`GET /api/usage`). |
| `todo quota [approve\|stop KEY]` | The quota rules for everything magic-todo starts (`magictodo/quota.py`, `docs/quota.md`; `GET /api/quota`): the live plan, the 90% reserve and any hold, the runaway rule in $ and %, pauses waiting for an answer, the biggest tasks and jobs this week. `approve`/`stop` answers a runaway pause (`POST /api/quota/answer`). |
| `todo outbox [-n N]` | What unattended sessions did outside this machine (`GET /api/outbox`); refreshes Gmail Sent in the foreground (`MAGICTODO_OUTBOX_NO_GMAIL=1` skips). |
| `todo restore --from SNAPSHOT --to DIR` | Copy a snapshot into another directory (see Backups). |

## Server (`bin/todo-server`)

`systemd/magic-todo.service` (a user unit; `systemd/install.sh` installs or refreshes it) runs
`bin/todo-server` on port 8377, all interfaces: `http://192.168.1.40:8377` on the LAN,
`http://100.64.0.10:8377` on the tailnet. It serves the JSON API under `/api` and the web app
(built from `web2/`, served from `web2/dist/`) at `/`. Logs: `journalctl --user -u magic-todo`. Interactive API docs: `/api/docs`.
On the tailnet it is also at **`https://desktop.example.ts.net:8445/`** (`tailscale serve`, tailnet only,
survives reboots): the URL to install the app from. See `docs/install.md`.

**Auth.** One shared secret in `~/.config/magic-todo/token` (made on first start, chmod 600).
Every `/api` request needs it, either as `Authorization: Bearer <token>` or as the `magictodo`
cookie. Requests from 127.0.0.1 skip it, unless they carry a proxy header (`X-Forwarded-For`,
`Tailscale-User-Login`), so traffic forwarded by `tailscale serve` still needs the token. The
web app's own files need no token.

**Alex's tailnet devices need no token** (todo dak1, 2026-11-16: a fresh browser profile on the desktop
had lost its cookie). A request whose client address is a tailnet address (100.64.0.0/10,
fd7a:115c:a1e0::/48) of an untagged device of the user who owns this machine is let in
(`magictodo/tailnet.py`: `tailscale whois`, cached 10 min per address). That address is real: uvicorn
takes `X-Forwarded-For` only from loopback (`tailscale serve`), and a direct tailnet connection can't
forge its source. Headers like `Tailscale-User-Login` are never trusted (any device can send them to
:8377). The LAN URL still needs the token, and so would a Funnel request (its address is public).
On the desktop itself, `http://desktop/todo` needs `/etc/hosts` to map `desktop` to its tailnet address
`100.64.0.10` (Ubuntu's default `127.0.1.1` points it at a port 80 where nothing listens; changed
2026-11-16, old copy `/etc/hosts.2026-11-16`). A fresh machine needs the same line.

**Setting up a device:** open this link once in its browser. It sets a ten-year cookie and
redirects to the app:

```
http://192.168.1.40:8377/login?token=$(cat ~/.config/magic-todo/token)
```

**Source.** Writes are logged with source `web`. A client can send `X-Todo-Source: ha` (or
`keep`, `nl`, `claude`, `android` for the Android app, `watch` for the Wear OS app, ...) to be logged
as itself. For `/api/capture` it is also stored as the task's `capture.source`.

**Once only (`X-Todo-Op`).** A write may carry `X-Todo-Op: <8-64 of A-Z a-z 0-9 _ ->`, its own id. The
server keeps the answer (table `client_ops`, 60 days) and answers a write with an id it has seen with
the same status and body plus `X-Todo-Replayed: 1`, without applying it again. The app sends one with
every queued write (see Web app, **Offline**), so a retry after a lost answer never ticks twice.

**API.** `{name}` is an id or a title fragment, the same as on the CLI. Errors come back as
`{"error": ..., "candidates": [...]}`: 400 for a bad request, 404 for no match, 409 for an
ambiguous name (`candidates` lists the matches). Dates and intervals take the CLI's syntax
(`friday`, `+3d`, `3w`). Tasks come back as stored (see Data).

| Route | What it does |
|---|---|
| `GET /api/tasks?due=&all=&list=&tag=&assigned=&not_tag=&q=` (`q`: a filter, as `todo list -f`) | `{version, today, tasks}`: the same rows as `todo list`, in tree order, each with `depth`, `context` (the parent path when the parent isn't shown), `artifacts` (count), `modified` (its last event's time) and `cost_usd` (its own Claude runs, API-equivalent; a run's cost changing moves the ETag). Sends an `ETag`; repeat with `If-None-Match` to get `304` when nothing changed. |
| `GET /api/tasks/{name}` | One task plus `path`, `subtasks`, `completions` and `chats` (`[{id, title, said}]`: the chats its page shows). |
| `GET /api/tasks/{name}/log` | Completion history. |
| `GET /api/glance` | The small payload for the phone widgets, the watch tile and the watch list: `{today, due, needs_you, running, queued, finished_unread, questions, text, chats}`. `due`: Alex's only (as `/api/summary`: no housekeeper list, no Claude jobs or their steps), overdue first, important before normal before someday on the same due date, at most 30, each `{id, title, due, late_days, repeat, list, context, priority}`. `needs_you`: Claude jobs handed back (tag `needs-alex`), newest first, `{id, title, question, asked}` (`question`: the hand-back as plain text, Markdown stripped, first 300 characters; `asked`: when the run finished). `running` / `queued`: Claude jobs running / waiting to start. `finished_unread`: top-level jobs whose newest finished run Alex has not seen (`{id, title, outcome, first_line, finished}`, newest first; subtasks never count; a handed-back job is in `needs_you` instead). `questions`: open `Ask Alex:` tickets. `chats`: the watch's Chats screen, the 4 newest open non-incognito chats `{id, title, running, turns: [{w: "d"|"c", t}]}` with their last 6 messages as plain text (docs/watch-chat.md). `views`: the pinned saved views `{name, slug, layout, builtin, query}` (launcher shortcuts). `week`: `{name: "This week", rows}`, that saved view's open rows not already in `due`, at most 15 (the watch's This week section; null once the view is deleted). `?view=NAME` (MTD-zo3sri, `views.glance_payload`): the same body plus `view: {name, slug, layout, builtin}`, and, unless NAME is the built-in Today, `due` holds that view's rows instead (sections with their caps; a week or month layout keeps what is due by today+6 or +30, overdue included, undated left out; a list layout keeps the view's sort and its undated tasks; at most 30; a completed row carries `done: true`) and `text` is "Name: a, b". An unknown name is `404`. `ETag` is a hash of the body (it also moves with runs and tickets); `If-None-Match` gets `304`. |
| `GET /api/refs` (`?hidden=1`: hidden rows only), `GET /api/refs/{ref}`, `PUT /api/refs/{ref}` (body `{hidden?: bool, scope?: "" \| "phone" \| "tablet" \| "desktop", state?: {...}}`, each optional) | `refs.py`. `GET /api/refs`: `{rev, refs: [{ref, kind, id, title, exists, status, url, route, hidden, scope, state, updated}]}` (one row per ref and scope that differs from the default; a hidden task's row carries its title and `status` open\|done\|archived). `GET /api/refs/{ref}` resolves any ref, hidden or not: the same fields (`exists` is false for a task that is gone, null for a ticket or doc not checked; `url` is `<app>/#/i/<kind>/<id>`, `route` the `#/i/...` part; a `run:` ref adds `task`, or `job` for a job's run: keys are `<task>@<completed|new>` and `job:<name>@<time>[#n]`, `refs.run_owner`; the app opens `#/i/run/<key>` as the task with `?run=<key>`, scrolled to that run). `PUT` sets what is given, deletes the row once it is back at the default, and returns the resolved ref plus `rev` and `events` (ids of the hide / unhide event a task's change on every device wrote, also in `X-Todo-Event`; the request's `X-Todo-Source` is its source); 400 for a malformed ref or scope, 404 for a task that does not exist; a task ref on every device (scope `''`) also moves `/api/tasks`' ETag. `state` is replaced whole. The app's remembered layout (Panes F11) is `state` on a row scoped to the layout class: `{"full": true}` ("Always open full screen", offered in the ⋯ menu while full screen: that item or screen opens full screen each time it is opened on that layout class; Stop opening full screen drops it) and `{"pop": {"w", "h", "x", "y"}}` (a popped-out window's inner size and screen position, saved as it closes, under the ref it was popped out for and the opener's layout class, which the window's name carries: `mtd-pop:<layout>|<ref>`; the next Pop out of that ref opens there, and a ref never popped out takes the newest window of its shape, an item's narrow one or a doc's or screen's wide one, from that layout class). A change sends a `refs` event `{rev}` on `/api/events`, so open apps refetch. A task hidden with Hide is left out of `GET /api/tasks`, `/api/summary`, `/api/agenda`, `/api/glance` and the saved-view lists unless the filter says `is:hidden` (or `all=1`); its row says `"hidden": true`. |
| `GET /api/views`, `GET /api/views/{name}` (one record), `GET /api/views/{name}/items?q=&group=&section=` (what it lists now, by `engine.py`: `{view, slug, count, total, group, focused, sections: [{name, slug, query, cap, count, rows: [{id, depth, context, title, list, due, priority, status, assignee, parent}]}]}`, rows only those the cap leaves), `PUT /api/views/{name}` (body `{query?, layout?, sort?, pinned?, position?, slug?, key?, icon?, sections?, group?, header?, badge?}`: 201 made, 200 changed), `POST /api/views/{name}/reset` (a built-in as shipped), `DELETE /api/views/{name}` (not a built-in) | `{views: [{name, query, layout, sort, pinned, position, updated, slug, key, icon, sections, group, header, badge, builtin}]}`. A change sends a `views` event on `/api/events`, so open apps refetch. `GET /api/tasks` and `/api/agenda` also take `view=NAME`. In the app: the Views section of the desktop sidebar and the chip row on the phone's Tasks screen (pinned views), every view in Ctrl-K, "Save as view…" / "Update view" beside the filter. |
| `GET /api/agenda?from=&to=&q=&view=&projected=&done=` | `{today, from, to, overdue: [item], days: [{day, count, minutes, items: [item], claude: {start, finished}}], speech}`; `item` is `{id, title, kind: due\|wake\|projected\|done, day, late_days, time, list, repeat, context}`. Days take the words `todo edit --due` takes. `q` is the filter language; without a `who:` term Claude's work is folded to the `claude` counts and the housekeeper's list is left out. |
| `GET /api/calendar?from=&to=` | His Google Calendar's events on those days, read-only (`todo agenda --events`): `{from, to, feeds, live, events: [{day, time, end, title, location, all_day, calendar, uid}]}`, one row per event per day it covers, sorted all-day first then by time. A dead or missing feed gives no rows, never an error. Not `/api/events`: that is the live SSE stream. See "Calendar events". |
| `GET /api/summary` | `{today, due, due_today, overdue, claude, titles, tasks, text}`. `text` reads aloud: "2 due: A, B". What is due for Alex: Claude's jobs and their steps are left out (`claude` counts the open jobs). HA's sensors, the morning notification and "What is due" read this. |
| `POST /api/tasks` | Add. Body: `title` plus optional `parent list due every from ("due") tags notes assignee assignee_cwd priority id`. `id`: the id the app gave a task made offline (4 characters of the id alphabet); kept unless taken, so use the id that comes back. 201. |
| `PATCH /api/tasks/{name}` | Edit. Body: any of `title notes add_note list due hide_until every from tags add_tags remove_tags assignee assignee_cwd assignee_result parent priority` (`high`, `low` or `null`). `null` clears; `every: null` stops repeating. |
| `POST /api/chats` | Start a chat with Claude (see **Chats**). Body `{text, about?, cwd?, incognito?, keep_min?, hold?, ticket?: {project, id, title?}}` (a chat about a job forks its session; docs/chat.md "From a reply box"); `hold`: its first turn waits for `POST /api/chats/<id>/start` (files are uploading). 201 `{id}`; 400 empty text; 404 unknown `about`. |
| `POST /api/chats/<id>/voice` | The walkie-talkie (docs/watch-chat.md 3, `voicechat.py`). Body: a recording (Opus/AAC/WAV; `?filename=`). Transcribed (Whisper large-v3, ~0.7 s warm) and sent as Alex's message: a reply when `<id>` is a chat, else a new chat with that id (`new`: the server picks; `?about=` a task). 201 `{id, text, new, run?, seconds: {transcribe, total}, via}`; 400 nothing heard, a task that isn't a chat, an incognito chat, or a bad id. |
| `POST /api/chats/<id>/start` | Let a held chat start. Body `{files?: [attachment ids]}`, the files sent with its first message (docs/chat.md "Files"). 200 `{id}`; 400 a file not on that chat; 404 not a chat. |
| `PATCH /api/chats/<id>` | Body `{keep_min: minutes \| null}`: how long an incognito chat is kept idle before it is erased (null: erased when you leave it). 200 `{id, keep_min}`; 400 not incognito or bad value; 404 unknown. |
| `DELETE /api/chats/<id>` | End an incognito chat and erase every trace of it (`chat.purge`; stops a running turn first). 200 `{erased}`; 400 not incognito; 404 unknown. |
| `GET /api/chats/search?q=WORDS[&ai=1\|quick]` | Search every chat (docs/chat.md "Search"). 200 `{query, results: [{id, title, created, archived, incognito, snippet?, who?, why?}]}`; 400 empty `q` or the AI search failed. `ai=quick` with an empty `q` only readies a Claude process (200, no results). |
| `POST /api/tasks/{name}/done` | Complete. Optional body `{"at": "2026-11-20"}` (a day, or a timestamp: when it was done; the next due date counts from that day), `"expect_due"`: the due date the client saw; for a repeating task whose due date is no longer that (done or changed elsewhere since) the answer is 409 and nothing changes. A repeating task comes back open with its new due date. |
| `POST /api/tasks/{name}/undo` | Undo the last completion. |
| `POST /api/tasks/{name}/snooze` | "Snooze". Optional body `{"until": "sat"}` (default tomorrow; `todo snooze`'s words). Due is unchanged. |
| `POST /api/tasks/{name}/unsnooze` | Undo the last snooze. |
| `POST /api/tasks/{name}/archive`, `/unarchive` | Archive (no delete) or bring it back. |
| `POST /api/tasks/{name}/move` | Body `{"parent": id}` or `{"parent": null}` for the top; `{"before": id}` / `{"after": id}` next to a sibling, in hand order; `{"last": true, "parent"?: id, "list"?: L}` the end of a group (see **Order**). |
| `POST /api/tasks/{name}/answer` | Body `{"text"}`: Alex's answer to a handed-back job (`actions.answer`): a `[day Alex] text` note, assignee `claude`, `needs-alex` tag off. |
| `POST /api/tasks/{name}/again` | Run a finished job again (`actions.run_again`): undo the completion if done, assign to Claude, `needs-alex` off. |
| `POST /api/tasks/{name}/model` | Body `{"model": "opus"}` or `null`: swap the `model:X` tag (`actions.set_model`). |
| `POST /api/unorder` | Body `{"parent": id}` or `{"list": L}` (`null` = Inbox): drop that group's hand order. `{"tasks": [...]}`. |
| `GET /api/history?limit=100&before=<event id>&mine=1` | The event log for the app's History screen, newest first: `{events: [{id, time, source, op, task, title, text, undoable, undone}], more}`. `text` is the one line ("Done · Clean toilets", "Snoozed until Sat Nov 14 · …", "Moved to house · …", "Added · …", "Given to Claude · …", "Important · …"). `before`: page back from that event; `limit` up to 500; `by=me` (or `mine=1`): only web, android, watch, keep, ha, cli; `by=claude`: every other source. Each event also has `detail` (the long text the change carries: the notes a task was added with, Claude's result, or what a notes change added; `""` otherwise; the app folds it by the brief rule), `verb` (the verb the change was: done, snooze, add, archive, unarchive, move, reorder, claude, takeback, due, priority, list, rename, notes, repeat, tags, edit; the app names its button by that verb's inverse) and `by` (me or claude). `undo`, `unsnooze` and `revert` events are not rows: the row they reversed has `undone: true`. `undoable`: false for undone rows and events that changed nothing. `q` (MTD-2plvgl): History's find line, run over the whole log, not just one page: words and "phrases" (in the title, the line, the source's name or the detail), `/regex/`, `title:`, `created:<7d` and other day ranges, `by:`, `-` to negate; a term that only fits tasks (`due:`, `list:`) finds nothing. With `q` the answer also has `matched` (how many in the whole log) and the first `limit` of them; the app sends what is typed 300 ms after typing rests (~0.3 s a search over 7,600 events). |
| `POST /api/events/{id}/revert` | Undo one event. `{reverts, skipped, task}`; 404 no such event, 409 already undone. |

Every task write (add, edit, done, undo, snooze, unsnooze, archive, unarchive, move, unorder, capture, and a task's hide / unhide through `PUT /api/refs`) names the event(s) it made in an `X-Todo-Event` header (comma separated, oldest first; an edit that also changes the parent makes two).
| `POST /api/capture` | Body `{"text": "...", "parent"?: name, "list"?: L, "assignee"?: "claude", "assignee_cwd"?: folder, "priority"?: "high"|"low", "due"?: date, "id"?: task id, "time"?: when typed}` (`id`, `time`: a line captured offline). Saves the text as a task at once, exactly as typed. 201, the task. See **Capture**. |
| `GET /api/pebble` | Every Pebble project's open, in-progress and blocked tickets (see **Pebble**). `ETag` / `304`. Never waits for pb. Also `billed`: scratch folder id -> its billed project (metrics.db `billed_projects`), shown on scratch chats' rows (docs/chat.md "Finer projects"). |
| `PUT /api/pebble/settings` | Body `{"extra": [folders], "hidden": [folders]}` (either; absolute or under `life/`). `hidden` is the whole list, kept for old clients: it becomes `project:<key>` rows in `ref_state` (shown projects left out of it are unhidden); `PUT /api/refs/project:<key>` does the same for one. The view. |
| `GET /api/pebble/{project}/docs` | A project's Markdown docs (`magictodo/projdocs.py`): `{project, folder, docs: [{path, title, size, mtime}]}`, the top-level `*.md` (README first) then `docs/**` (no hidden, `_archive`, `node_modules`, `venv`, `dist`, `build`; at most 500). `{project}` is the Pebble key or the folder under `life/`. 404 unknown. `todo doc PROJECT`. |
| `GET /api/pebble/{project}/doc?path=` | One `.md`/`.markdown` file anywhere under the project folder, read-only: `{project, folder, path, title, size, mtime, text}`. 400 for an absolute path, `~`, `..`, a hidden part, not Markdown, a symlink leaving the folder or over 2 MB; 404 missing. `todo doc PROJECT PATH`. |
| `POST /api/pebble/refresh` | Scan for projects again and re-read changed ones (in the background). The view. |
| `POST /api/pebble/{project}/{id}/answer` | Body `{"text": "..."}`: Ask Alex answered. A pb comment `Alex (in the to-do app): ...` and the ticket set open. `{project, ticket}`; 404 unknown, 409 not waiting on Alex. |
| `POST /api/pebble/report` | `{text, project?, folder?, kind?: bug\|task, priority?: 0-4 (1), context?: {page, url, task, folder, ticket, build, device}, screenshot?: "data:image/jpeg\|png\|webp;base64,..."}`: a new ticket (Pebble "Reporting a bug"). `{ticket: {project, path, id, title, type, priority, screenshot}}`; 404 unknown project, 400 bad input, 502 pb failed. |
| `POST /api/pebble/{project}/{id}/unanswer` | Take an answer back while no session has picked it up: a comment saying so, and blocked again. 409 otherwise. |
| `POST /api/say` | The older name for capture, kept because HA's `rest_command.magictodo_say` calls it. Body `{"phrase": "..."}`. 202 `{id, time, source, phrase, task}` (`id` is the capture id, `task` the task id). |

```sh
T=$(cat ~/.config/magic-todo/token)
curl -H "Authorization: Bearer $T" http://192.168.1.40:8377/api/summary
curl -H "Authorization: Bearer $T" -H 'Content-Type: application/json' \
     -d '{"title": "Clean toilets", "every": "3w"}' http://192.168.1.40:8377/api/tasks
curl -X POST -H "Authorization: Bearer $T" http://192.168.1.40:8377/api/tasks/toilets/done
```

## Capture

One input for everything: the app's capture bar, HA voice (`/api/say`) and lines added to the Keep
note all go through `magictodo/capture.py`. Nothing typed or said is lost:

The text becomes an open task at once, **exactly as typed**: title = its first line (cut at a word
near 100 characters, ending `…`), notes = the whole text if the title doesn't hold all of it. The
task gets a `capture` record (below). Lines from the Keep note are also due today, so they stay in
the note; a job typed on the app's Claude tab is assigned to Claude (`"assignee": "claude"`).

The app's new-task box (phone sheet, tablet/desktop bar) also takes photos, recordings and files
(the chat's Photo / Record / File icons beside Add and Claude, paste, drop; todo rrfw). They wait as
chips and go up to the new task (`POST /api/tasks/<id>/attachments`) once the capture is made; a job
for Claude is captured unassigned and handed to Claude only after its files are up, so it never starts
without them. Offline the icons are hidden (an upload needs the server). Sharing photos or files from another
app into the Android app's "To-do" / "To-do: Claude" does the same through its outbox, offline too (README "Android app",
MTD-nf2d90).

**Add inherits the view** (UI 16, `web2/src/lib/filing.ts`): opened on a filtered Tasks or calendar view, the
app's Add starts with that view's filing terms as removable chips (`list:house` files into House, `#fun` tags it,
`p:high`, one due day, `under:` a parent; `who:` never), and in the app's Add box only, explicit typed terms
(`#tag`, `list:x`, `due:fri`, `p:high`, `every:3w`, whole words) become chips and leave the title. The record keeps
the line as typed (`typed` in the body). Voice, the watch and the Keep note are never parsed; Claude is not involved.

Nothing rewrites a capture afterwards. Until 2026-11-12 Claude (todo-nl's `refine()`, run by
`todo-inbox`) "tidied" each capture (title, due, repeat, parent, assignee) or applied it as a
command about other tasks, with an Undo. Alex had that removed (todo task njqt). Tasks captured
before then may still carry its keys in `capture` (`status`, `summary`, `fields`, `others`,
`events`, `refined`, `undone`, `skipped`); nothing reads them. Their events (`refine`, and
`group` on the changes) stay in the log.

**`task.capture`** (null on tasks not made by capture):

| Field | |
|---|---|
| `id` | Capture id, 8 hex chars. |
| `text` | Exactly what was typed or said (with typed terms, the whole line, terms and all). |
| `source` | `web`, `ha`, `keep`, ... |
| `time` | When it was captured. |

```sh
curl -H "Authorization: Bearer $T" -H 'Content-Type: application/json' \
     -d '{"text": "clean the gutters"}' http://192.168.1.40:8377/api/capture
```

## Pebble (`magictodo/pebble.py`)

The Claude tab shows the Pebble tickets of Alex's code projects (read-only), and he answers `Ask Alex:`
tickets there. Nothing is copied into the database.

- **Projects:** every folder under the Drive `life/` tree (`MAGICTODO_LIFE` overrides) holding a `.pebble/`,
  found by a scan 6 levels deep that skips `_archive`, `node_modules`, `venv`, `.git`, `.sl`, `dist`,
  `build` and the like, plus folders added by hand, minus hidden ones. Folders added by hand are
  `extra` in `~/.config/magic-todo/pebble.json`; a hidden project is a `project:<key>` row in `ref_state`
  (Hide, `todo hide project:KEY`; docs/design-panes.md F3), and an older file's `hidden` folder list is
  moved there the first time it is read. A project unhidden that way is read at once. The scan runs again every
  10 minutes, so a new project shows up by itself. Each project's key in the API is its folder name
  (`parent-name` when two share one).
- **Tickets** come from `pb` run in the project folder (`pb list --all --flat`, then
  `pb list --status S --all --flat -v` for each of in_progress/open/blocked that has tickets: `-v` over
  everything takes 18 s on the biggest project). pb is found on PATH or in `~/.nvm` (the server runs under
  systemd with a bare PATH; `MAGICTODO_PB` overrides), and its folder goes on the subprocess's PATH for node.
- **Never blocks:** a project is read again only when a file in its `.pebble/` changed (mtime + size),
  reads run on a background thread (6 projects at once), and `GET /api/pebble` always answers from the
  cache (`refreshing`/`loading` say a read is going; the app polls every 2 s until it ends). A request
  more than 15 s after the last check kicks one. The cache is kept in
  `~/.local/share/magic-todo/pebble-cache.json` (with a version, so new code drops an old cache), so a
  restart serves the last tickets at once. A cold read of all 25 projects takes about 20 s.
- **Ask Alex** = a `blocked` ticket whose title starts "Ask Alex" (the rule in every project's CLAUDE.md),
  or "ZZ test Ask Alex" (a test one, shown with its ZZ prefix).
  `recommended` is the first sentence after its "Recommended default:" / "Recommendation:" (or its
  "Default YES/NO"), when short enough for a one-tap answer.
- **Answering** adds a comment `Alex (in the to-do app): <answer>` (the one-tap answer says
  `Go with your recommended default: <it>`) and sets the ticket `open`, so the next session that runs
  `pb ready` picks it up (the backlog worker starts a session on it in a project it works, a managed job
  gets it as input, and with `coord_followup` on the dispatcher may add a Claude task for any other project:
  "Coordinator: follow-through" under Claude tasks). **Take back** (the app's Undo) works while it is still open: a comment that the
  answer was withdrawn, and `blocked` again. The answered ticket is re-read with `pb show` into the cache.
- **Reporting a bug** (todo yhtg): the app's Report button (on every page: the menu, the command palette
  and a shortcut) and `todo ticket file` write a new ticket with `pb create` in the relevant project, and
  wait for its id (about a second). Project: the one picked; else the project the given folder is in (the
  deepest `.pebble` project at or above it; a parallel job's share `shares/<rel-with-dashes>/<task>/` counts
  as its main copy); else magic-todo itself (`life/personal/magic-todo`). The app's default is the page's
  project (a Pebble project or ticket in view, or the folder of the task in view: where its Claude run ran, else
  its assigned folder, MTD-dpj2xj), else magic-todo; Alex can
  pick any other. Title: the report's first line (cut near 90 characters); description: all of it, then
  where he was (page, URL, task, folder, ticket, app build, device). A bug is `--type bug`, an idea
  `--type task`, both P1 by default (ahead of the P2 backlog), so magic-todo's backlog starts a Claude task
  on it by itself; other projects get it on their next ticket session. The draft stays on the device until
  it is filed, so a failed send loses nothing.
  **Screenshot** (MTD-dpj2xj): opening the sheet first copies the page as it is (`web2/src/lib/screenshot.ts`,
  modern-screenshot in a lazy chunk, viewport-sized JPEG, scroll positions kept; the sheet, menus and tooltips left
  out). The sheet shows it as a thumbnail; a tap leaves it off. Sending waits at most 4 s for it, and a page that
  can't be copied just files without one. The server saves it as `data/attachments/reports/<project>-<UTC
  time>.jpg` (in Drive, beside task attachments) and adds `- Screenshot: <path>` to the description, so the
  session working the ticket can open it. `todo ticket file --screenshot FILE` does the same from a script.
- **Tests** only ever write to a temp `.pebble` (`tests/test_pebble.py`, `tests/test_web.py::test_pebble_view`;
  `conftest.py` points `MAGICTODO_LIFE` at a temp dir for every test). Real pb costs about a second a call, so
  `conftest.py` sets `MAGICTODO_PB` to the shared stand-in `life/devtools/pebble-fake/pb` (stdlib Python, same
  `.pebble/issues.jsonl` format; its README says what it covers and how other projects use it). It is
  checked against the real pb by `devtools/pebble-fake/test_contract.py`; `tests/test_pebble_real.py` is the one
  magic-todo test that runs the real pb end to end. Production code always uses the real pb.

## Pebble backlog (`magictodo/backlog.py`, timer `todo-backlog`; todo r2rq)

Every 10 minutes `todo backlog tick` works the Pebble tickets of every enabled project without anyone
starting them. Design, the judge and the per-project defaults: `docs/backlog.md`. In short:

- A ready ticket (open, no open blocker, not an epic, not `Journey` or `Watch: watch on adb`, an `Ask Alex` only once
  answered) becomes a Claude task `<ID>: <title>` in the project's folder, tagged `backlog`; the ticket
  goes `in_progress` with a comment naming the task. The dispatcher runs it like any Claude task
  (max_parallel, quota.py's gate, retries, Stop/Reply in the app). A done backlog run does not push to the phone.
- **The judge** (`magictodo/backlog_judge.py`, todo cpbz): each tick one sonnet `claude -p` call gets the
  facts (plan usage %, quota headroom (pace left out: display-only), what is running, ready tickets per project with past
  failures, stale in_progress tickets, projects due a review, recent outcomes, spend, what Alex did
  lately) and decides what to start, retry (optionally another way), split, drop, release and review,
  each with a one-line reason in the log and `todo backlog`. `backlog_per_day` (10), `backlog_parallel`
  (2), `backlog_review_days` (2), `backlog_stale_h` (72) and `backlog_max_tries` (2) are hints it sees,
  not caps. Unchanged facts reuse the decision for an hour; if the call fails, the old rules decide.
- Self-healing: a run that ends with its ticket still in_progress puts it back to open (done) or
  blocked with the run's first line (handed back); the judge then retries, splits or drops it with a
  comment (no Ask Alex: the worker and its sessions make the calls themselves, docs/backlog.md).
  Stop or archive the task: the ticket is released and skipped for 7 days.
- A `model:sonnet` task per project (one at a time) re-checks the blocked tickets: closes
  obsolete ones, reopens the ones whose reason is gone; never closes Journey tickets, leaves Ask Alex
  ones unless moot.
- Projects: magic-todo on; hidden, job-owned (a managed job's project) and dormant (no ticket made or
  closed in 14 days) off; other active ones on. `todo backlog project DIR on|off|default` overrides.
- Kill switch: `todo settings backlog=off` (`review` = only the blocked-ticket reviews). Pause-all
  and quota.py's hold (out of usage, 90% of the week used) stop starts too. State:
  `~/.local/share/magic-todo/backlog.json`.

## Projects and ETAs (`magictodo/projects.py`, `todo projects`; todo c9qn)

Every project with Claude work running or queued, each with what runs now, what is left and an ETA
range. Read-only; the model is in `docs/projects.md`.

- `todo projects` (GET `/api/projects`; `--all` / `?all=1` adds projects nothing is set to work).
- `todo projects NAME` (GET `/api/projects/{name}`): one project (a path fragment, `magic-todo`) or a
  ticket / epic id (`MTD-08toew`: its open descendants and the open tickets they wait on), with the
  longest blockedBy chain, the queued jobs and the waiting tickets. `--json` for scripts and chats.
- `todo projects --backtest` (CLI only, ~20 s): replays past ETAs against when the work really finished
  and sweeps the pace settings (`magictodo/eta_backtest.py`; results in `docs/projects.md` "Backtest").
- App: `#/projects` ("Projects" in the command palette), `web2/src/screens/Projects.tsx`. Tapping a project
  opens it on its State doc with a link to its page; the lists and docs are behind Details (MTD-r2d57p).
  Projects are grouped as the folder tree of life/ (todo 84aj). Each area is a fold showing "N projects, R running,
  Q queued, T tickets left", nested projects are indented under their parent, and a folder with no project of its
  own is a sub-line ("wear/"). Areas with work running or queued start open, a filter opens all of them, and folds
  are remembered per device.
  The header has Sort (Activity, Name, ETA, Tickets left, Recently active), Find and Filter like every list:
  words, `is:running`, `is:queued`, `is:blocked`, `is:open`, `project:` (MTD-i3hy0d). Chats takes `is:archived`
  / `is:any` and the System ticket list `is:running`, `is:blocked`, `p:high|low|none` the same way
  (`docs/design-declutter.md` 4.5).
- `todo doc PROJECT [PATH]` (MTD-aztc61): list a project's Markdown docs, or print one (`--json`, `--cached`);
  GET `/api/pebble/{project}/docs` and `/doc?path=`. In the app an open project shows its **Docs**; any
  doc opens in the Markdown viewer (`docs/markdown-viewer.md`).
- `todo state [PROJECT] [--refresh]` (GET / POST `/api/projects/{name}/state`): each project's **State doc**,
  a short markdown page for Alex (works now, changed lately, in flight, waits on Alex), kept in table
  `project_state` and `data/states.json`, rewritten by one sonnet `claude -p` after a job's commits land
  (`magictodo/projstate.py`, `docs/project-state.md`). POST queues a background refresh; `--refresh` runs one here.

## Home Assistant

`sensor.todo_due` / `sensor.todo_overdue`, `rest_command.magictodo_done` / `magictodo_say`, a 09:30
phone notification of what is due, and a To-do dashboard. See `docs/ha.md`.

## Web app (`web2/`)

React + TypeScript + Vite + Tailwind (design and every decision: `docs/design-v2.md`,
`docs/design-v2/README.md` with screenshots; code layout and commands: `web2/README.md`). The server
serves the **built** app from `web2/dist/` at `/`, with `Cache-Control: no-cache`.

**Build.** `web2/run build` type-checks and builds into `web2/dist/`. node_modules never goes in Drive:
`web2/run` mirrors the sources to `~/.local/share/magic-todo/web2-build/` and builds there.
**`web2/dist/` is committed** with the source change that produced it, so the server needs no node, a
fresh checkout or a reboot just works, and `systemd/install.sh` has nothing to build.
`dist/build.json` holds a hash of the sources; `tests/test_web.py::test_dist_is_built_from_sources`
fails when dist is stale. Going live after a build: `systemctl --user restart magic-todo` is not
even needed for front-end changes (files are read per request); restart only when `server.py` changed.

Open `https://desktop.example.ts.net:8445/` (tailnet, installable) or `http://192.168.1.40:8377` (LAN).
A browser without the cookie gets a sign-in screen that takes the token (or use the login link above).
Phone (< 768 px): one column, capture bar and four tabs at the bottom. Tablet: a left rail, the task as a
right-hand sheet. Desktop (>= 1200 px): sidebar, list and task side by side, keyboard driven. The sidebar shows the
first five pins and Projects, then folds: More (the other pins, History, Activity), Lists, Tags; `[` (or its header
button) folds it to an icon rail and `]` hides the open task's pane, both remembered per device; `i` folds the task's Time and files panel. The phone's Browse
(tap a screen's title) lists places in the same order with the same folds; the tablet rail hides with `[` or its top
button. Lists (todo 84aj, `docs/design-ground-up-ui.md` 3.5 "The folder tree") shows Inbox and the plain lists
(coffee, housekeeper, review), then a folding tree of life/: area > subfolder > project. The `house` list is merged
into the house area. Each node's count covers its whole subtree, and clicking a node shows all its tasks, subtree
included (`list:life/house`). A node with only chats opens its chats; one with only tickets opens its project's
tickets. Folds are remembered per device. Nodes with nothing open are hidden until "Show empty folders" is on, and
folder runs with a single child collapse into one row. Every list's header is the same: Sort, Find, Filter, `⋯`; on the phone Sort is the Filter sheet's first group
where a screen filters (`docs/design-declutter.md` 4.4).

- **Today**: a seven-day strip, a Claude strip when a job needs you, then Overdue, Due today and Next up
  (the coming week, including repeating tasks that come back then). Tick = done: the row leaves (or
  moves to its next date) and the phone buzzes once; nothing pops up. Undo is in **History** (below).
  Touch: swipe right = done, left = Snooze (tomorrow; History has Undo and Pick a day); a done task swiped left is archived. Desktop: the moon on hover, or `s`.
- **History** (`#/history`; the phone's `⋯` menu, the sidebar, the palette, `g h`): every change newest first,
  grouped by day: "Done · Clean toilets", "Snoozed until Sat Nov 14 · …", "Moved to house", "Captured",
  "Given to Claude", "Important", with when and from where (App, Watch, Keep, Voice, Terminal). Since UI 17 it is
  the built-in view record `history` (`kind:change by:me`, grouped by day) over the item engine
  (`web2/src/lib/items.ts`): the find line narrows it (words, scattered letters, `/regex/`, `created:`), and the
  Mine / Claude's / Everyone chips are a typed `by:` (`by:me,claude` is everyone). Each row has a button named by
  the inverse of what the change was (Not done, Archive, Unarchive, Unsnooze, Due date back, …) that
  undoes it; on touch a swipe left on the row does the same (MTD-4nvrc3; the row stays, struck through) (any event, however far back: `POST /api/events/{id}/revert` puts back each field that still holds
  what the event left and keeps later changes to other fields; a field changed again since is named in a
  brief note) and a snooze row has **Pick a day**. An undone row stays, struck through. `by:claude` is
  everything not from Alex's own hands (Claude's sessions, phrase edits, the housekeeper's Keep ticks). Not undoable: an undo itself
  (undo, unsnooze, revert: make the change again instead), a row already undone, an event that changed
  nothing. The only pop-ups left are a red failure bar that stays until dismissed (a write refused, a
  queued change that couldn't be applied) and a brief "link copied". `u` / Ctrl+Z undo this device's
  newest change that can still be undone.
- **Snooze**: Tomorrow / This weekend / Next week / In 3 days / pick a day. The task keeps its
  due date (comes back late); the task page then says "Snoozed · back Sat Nov 14" with **Unsnooze**.
- **Tasks** (was "Everything"; route `#/all`, phone bar Today · Tasks · Claude · +): every task by list, as a tree you can fold (remembered per device); a filter box, and filter
  chips Repeating / Claude / Responsibilities / Fun / Show done (Fun and Responsibilities are either/or). Repeating tasks resting until their next date show dimmed with
  "next Feb 9". Lists are the `list` names that exist (no list = Inbox).
- **Task page** (files, time and run info sit beside it or under **Time and files**, a pane of its own: collapse it or press `i`, and its "..." has Full screen, Pop out and Copy link; docs/design-declutter.md 4.6). A Claude task's conversation shows Alex's words, Claude's last words of each turn, its question and result; the commentary and work between fold into one "Worked: 37 steps, 9 updates" line that opens into them (4.7):
  title (tap to edit), Done / Snooze, and the sentence that explains completion-based
  repeats. Property rows open editors (bottom sheets on a phone): Due (quick days, date, time, no date),
  Repeat (every N days/weeks/months/years, counted from completion or on a fixed schedule, or not),
  List (or a new one), Tags, Give to Claude (+ the folder it works in). Subtasks (tick, open, add, to any
  depth; the phone's back gesture goes back up), Claude's result and notes as Markdown (Edit, Ctrl+Enter
  saves), history (days between completions against the target, each completion with how late it was and
  where it was ticked, Undo last completion). Menu: Give to / take back from Claude, Move to… (a list,
  out of its parent, or under another task), Copy link, Archive (with Undo).
- **Capture bar** (one input; Enter saves, Shift+Enter new line): `POST /api/capture`; the task shows
  at once, exactly as typed. On the Claude tab ("Give to Claude") it is assigned to Claude. Typed while a list is open in
  Tasks, it goes into that list.
- **Claude** (UI 10: the saved view `claude`, drawn by the list engine like Today and Tasks; sections **Needs you**,
  **Unread**, **Questions** and **Tickets** (Pebble, drawn beside the engine's sections), **Running**, **Queued**, **Finished**, each capped with "Show all"
  (`?section=`). The usage line is the header (one line; opens to the card, the choice kept per device). Rows are the
  ordinary rows: no answer box on a list row; open the row, answer in the page's composer, and the next one opens.
  Old addresses redirect: `?seg=needs|finished|running|questions` open that section, `seg=chats` is the Chats screen,
  `project=<folder>` is `q=project:<folder>` (`project:` is `list:` since UI 20; the filter shows that project's questions and tickets and a box that
  gives Claude a job in its folder); `seg=system` is still a page (Jobs, Projects, Outbox). Swipe right on an unread
  finished row, or "Mark all read" on Unread, marks it seen (server-side). The older description of the segment bar
  follows and is superseded.)
- **Claude** (an inbox: a sticky row of segments, one shown at a time, the last remembered per device; with none
  remembered the first that isn't empty; `#/claude?seg=needs|finished|running|questions|system` opens one; the row is
  the same on every layout, it scrolls sideways on a phone): **Needs you** (handed-back jobs: a card of at most
  200 px with Claude's first 3 lines and an answer box), **Finished** (top-level jobs only, never a subtask;
  unread first with a lime dot; a swipe left archives one (it leaves Finished; Undo in History); opening one, a swipe right or "Mark all read" marks it seen, on the server, so every
  device agrees; a watch capture Claude filed for Alex says "Filed for you"; first line of the result, the files it
  produced, duration, cost, model), **Running** (live last step, a ticking clock, segmented subtask progress, and
  Queued: each waiting job with why it waits, a queued reply, a retry, or the day a repeating job starts), **Questions** (the Pebble
  `Ask Alex:` tickets below), **System** (Jobs with Orphans, Pebble Projects, and the Outbox: a line per job per day,
  "blackfriday · 142 pages opened today", opening to its rows). The tab badge is an amber number for Needs you and a
  lime dot when Finished has unread; Questions are not in it. Today's Claude line says "n need you · m finished". A job is the task plus its newest run record (`GET /api/runs`, kept current by `run`
  and `step` events): running beats a queued reply, which beats `needs-alex`, then assigned (queued),
  then done.
- **A Claude job's page** (`/activity`): status line (running clock, model, attempt, cost) and the working
  folder; **Needs you** with the question and the answer box when handed back; a **Now** card while
  it runs (Claude's latest words and the tool call in progress); the Result when done; subtasks ticking as
  Claude works ("Working" on the first open one); **Files** it wrote (open through `/file`); the
  **Activity** timeline (each step with its tool and time, tool calls expand to input and output, the last
  8 with "n earlier steps", earlier runs of a repeating job on request). A **reply box** is pinned under
  every job with a session ("Reply while it works…", "Reply…",
  archived ones too): answers go to `POST /reply` and continue the same session; a job with no session (never ran) falls back to notes +
  assign again. Once Claude has stopped working (handed back, done, failed, stopped) the page leads with
  what Alex reads: the question or Result, Deliverables, the subtasks still open (Claude's ticked ones
  behind "n done"), and Alex's own notes (todo-dispatch's `[date Claude]` copies of its answers behind
  "n notes from Claude"); the model, cost, folder, files and Activity timeline fold into one closed
  **Claude's log** row (todo task 2yjh). A handed-back job's answer box is pinned at the bottom like the
  reply box, so it is in reach however long the question is. The Result shows only its first one or two
  sentences; the rest sits under a closed **Details** (a result that opens with a table or list is shown
  whole), and the Claude tab's Finished rows show the same headline (`web2/src/lib/headline.ts`, todo
  task ezww). While it runs, **Stop** (next to the clock) asks first ("Stop Claude now?" with Keep going /
  Stop), then stops it: the page says Stopped, the feed "Stopped by you", the reply box stays to continue
  it, and Run again gives it back to Claude. While queued, the page has the **Give to Claude** switch, **Model** (Default / Haiku /
  Sonnet / Opus: the `model:` tag) and **Folder** (`assignee_cwd`).
- **Pebble** (on the Claude tab): **Questions** has the `Ask Alex:` tickets of every project, grouped
  by project (groups of more than 6 start folded), each with its id, age, what it waits on and the
  recommended answer. A tap opens it in place (on a desktop: in the detail pane, `?pt=<project>:<id>`, Esc
  closes) with the whole description as Markdown (single line breaks kept), its comments, **Use the
  recommended answer** and an answer box; answered, it says so with **Take back**.
  **Projects** lists each project's other open tickets (in progress first), folded per project, each opening
  to its description (System segment). The Questions segment counts unanswered asks; the tab badge does not.
  In both, the chevron folds a project's group and tapping its name opens the **project page**
  (`#/claude?project=<key>`, the Claude view narrowed to `project:<key>`; Settings' project rows link there too).
  It opens on the project's **State** doc (`docs/project-state.md`) in the Markdown viewer, then **Right now**
  (running and queued jobs, Ask Alex tickets), with the ETA, chain, blocked tickets, docs and where the State
  came from behind **Details** (`web2/src/components/ProjectFront.tsx`, MTD-r2d57p); then a box that
  gives Claude a job in the project's folder (`/api/capture` with `assignee_cwd`, so no routing), that
  folder's Claude jobs (waiting, running, queued, the last 5 finished), its questions and its other open tickets.
- **Claude usage meter** (todo task 0e13; `web2/src/components/Usage.tsx`, `magictodo/usage.py`): the top of
  the Claude screen shows the plan's 7-day usage and whether it is on track to run out. The bar's solid part is
  used, its soft part is what this week's average pace adds by the reset, the tick is where an even pace would be
  now. Status: **On pace** (lime, projected under 85% at the reset), **Close** (amber, 85-100%), **Over pace**
  (coral, says when it runs out), **Out** (at 100%). Tap it for the week's % through, the 5-hour window when
  the monitor has one, this week's runs from the app by project (API-equivalent $ from `metrics.db`, a resumed
  session counted by its increase, and ~% of the quota at `quota.pct_per_usd()`: 0.055 %/$ on Max 20x, scaled
  by the plan), the quota part (a runaway pause waiting for Alex with **Approve more** / **Stop it**, the
  90% reserve's hold, the rules in one line; it opens the card by itself; `docs/quota.md`), the pace for information (it holds nothing),
  a **graph of the week's used % over time** at the top of the open card (todo vffj, `web2/src/components/UsageGraph.tsx`,
  `web2/src/lib/usagegraph.ts`): the used line in the status colour from the week's start to now, the dashed diagonal of
  an even pace, the 90% reserve, and a dashed projection to the reset (or to where it runs out); hover or touch shows the
  reading at that time. Data: `usage.history` in `GET /api/settings` / `/api/usage` (`usage.history()`: this week's readings,
  the last in each half hour), from `~/.local/share/magic-todo/usage-history.jsonl`, which `usage.state()` appends to
  whenever it reads the real monitor files (at most every 10 min; the dispatcher's quota sweep calls it every poll, so
  the curve fills while the app is closed; 8 weeks kept). `tools/usage_backfill.py` fills a week from the transcripts with
  the monitor's own %-per-token calibration (run once for the week of 2026-11-18; rerun is safe),
  and how old the reading is. The header names the plan and its price (`Max 20x · $200/mo`: `usage.plan()`,
  live from the account's OAuth profile, re-checked hourly; if that fails, the last live reading or the
  `~/.claude/.credentials.json` tier, flagged "from the last login, may be out of date"). "By project" is the billed
  project (todo task 81t8, `magictodo/billing.py`): a task with no folder runs in `scratch/<id>`, and when its run
  ends that folder is given a real project, kept in `metrics.db` table `billed_projects`: the folder the task has
  since been given; else the project its Write/Edit calls and artifacts were in (nearest repo above the file,
  else `area/subfolder`, else the area); `ZZ test` tasks go to `personal/magic-todo`; else one haiku call (no
  tools, `kind` `bill`) names a folder or a short category for folderless errands (`shopping`). Until then it
  shows as `one-offs (unsorted)`; `todo metrics attribute` retries. Over pace or out puts a coral `!` on the Claude tab (every screen); the desktop sidebar shows a one-line
  meter above its footer only while quota is alarming (Claude's System line always has it). Data: `usage` in `GET /api/settings` (refetched on `settings`/`run` events, polled every 5 min while the stream is up and every 15 s while down), also `GET /api/usage`.
  Source: the usage monitor (`life/devtools/claude/claude-usage-monitor`): `~/.cache/claude-usage-bar`, rewritten
  every 5 min by `claude-usage-bar.service` (live % from the logs, calibrated hourly), else its hourly anchor
  `~/.cache/claude-usage-monitor/anchor.json` (`MAGICTODO_USAGE_BAR` / `MAGICTODO_USAGE_ANCHOR` move them). The
  projection is the monitor's 7-day one: used % / share of the week gone, so one busy hour doesn't turn it red.
- **Find** (UI 13): the line at the top of every list (hidden until opened: `/` or the header's Find on every layout;
  its text is the address's `q`) narrows the open view; Tab, or "Everywhere: N more", widens it (`#/all?q=..&in=all`;
  `#/search` is an alias) to the search below. Arrows move through the rows, Enter opens one; an empty find offers
  "Add as a task". Everywhere searches:
  every task, open, done and archived, by title, notes, #tags, Claude's result, the text typed at capture,
  its parent and list; and the open Pebble tickets of every project by title, description and comments.
  Every word must match, at least one in the item's own text. Groups Tasks / Done / Archived / Pebble tickets;
  a line under a result shows where the words were when not in its title. Enter opens the first, ↓ moves into
  the results, Esc clears. On the phone the header button on Search opens the command palette.
- **Fuzzy find and frecency** (todo p87y; `web2/src/lib/fuzzy.ts`, `frecency.ts`): every search box (Search, the
  palette, Move to, Blocked by, the Tasks filter, the chat's Project and a job's Folder) takes a word either as
  typed or as its letters in order with gaps, fzf style ("cln tlts" finds "Clean toilets", "mgtd" magic-todo).
  As-typed matches always rank above scattered ones; word starts and tight matches rank higher. Scattered letters
  need 3+ letters and only count in titles and names (not notes). Frecency: each pick adds 1 to a per-device score
  (localStorage `mt.frecency.v1`) that halves every 14 days; it lifts a match up to 1.75x (palette, pickers), breaks
  ties (Search), and orders the lists before anything is typed (recent tasks in the palette; projects also count
  where Claude's jobs ran). Pickers rank all items themselves and render the best 60, so nothing is cut off. Speed:
  20,000 titles rank in under 20 ms per keystroke (`web2/tests/fuzzy.test.ts`, run by `tests/test_web.py`).
- **Regex search** (todo z83k; `web2/src/lib/regex.ts`, `magictodo/textmatch.py`): in every search box, a query
  starting with `/` is a regular expression instead of words, case ignored, never fuzzy: `/clean (toilet|sink)s?/`,
  `/^call /`. The closing `/` is optional (it matches while you type). In the Search box and the filter language it
  is one term among others (`/dent(ist|al)/ list:house`, `-/later/` to exclude): it ends at a `/` followed by a space
  or the end, so it may hold spaces; `\/` is a literal slash; it matches the title and notes (Search: every field it
  searches). Palette, Move to, Blocked by and the project pickers treat the whole box as one regex. A bad pattern
  matches nothing: the `.*` button (Search, chat search, the filter box and its sheet, the palette) turns red with
  the reason, a filter chip goes dashed. The `.*` button turns the words into one `/regex/` and back. The server
  does the same for `todo list --filter` (query.py) and the chat search (`todo chat --search "/re/"`,
  `GET /api/chats/search`; a bad pattern is a 400). Shared cases in `tests/cases/query.json`; `web2/tests/regex.test.ts`.
- **Settings**: parallel sessions, daily cap (with today's use), tries, model (`PUT /api/settings`);
  Pebble projects (each with its counts, a switch to hide it, Add a folder, Rescan);
  connection status, refresh, sign-in state, Install.
- **Command palette** (Ctrl/Cmd-K; on the phone, the header button on Search): every action on the selection or the task under the
  cursor (done, snooze, unsnooze, due, repeat, list, tags, add a subtask, rename, move to,
  Claude, sort its subtasks by due, undo last completion, copy link, archive), new task, search everything (opens Search),
  sort this list by due, shortcuts, refresh; every view, list and tag; then the tasks (all of them, with
  their parent and tags searchable). Typing a task's title puts the tasks first; Enter on nothing adds it.
- **Keys** (desktop, or a tablet with a keyboard; `?` shows them all, from `src/keymap.ts`): `j`/`k` move,
  `x` done, `s` snooze, `m` move…, `c` Claude, Del archive, `u` or Ctrl+Z undo (this device's
  newest change, see History), `d`/`l`/`t` due/list/tags, `p` priority (then 1/2/3), `b` blocked by, Shift+`r` repeat,
  `r` reply to Claude, `a` add a subtask, F2 rename, Shift+`c` chat, Shift+`i`/`u` mark read/unread, `.` the last verb
  again on what is selected now (UI 15: every verb works on the selection with the task closed; the ones that take a
  value open the line), `n` new, `/` search,
  Space select, Shift+`j`/`k` extend, Ctrl+A all, `g t`/`g e`/`g c`/`g h`/`g s` go, `g p`/`g o` to the open task's parent/root, Ctrl+↑/↓ reorder,
  Ctrl+→ into the task above, Ctrl+← out a level, Esc. The cursor follows the mouse only when it moves.
- **Multi-select** (desktop and tablet; on a phone: long-press a row, Select; in Select mode each row has a handle that reorders): Space, Shift+`j`/`k`, Ctrl/Cmd-click, Shift-click a range, Ctrl+A.
  The bar at the bottom is `SURFACES.bar` in `src/verbs.ts` (desktop: Done, Snooze, Due, Move, Priority, Tags,
  Claude, Archive; phone: `SURFACES.phoneBar`), plus More for every other verb in the line; each is one History row per task.
- **Drag** (with a mouse, in Tasks and a task's subtasks): the top or bottom of a row puts it above or
  below (hand order, see **Order**), the middle makes it a subtask, a list in the sidebar or a list's
  header moves it to the end of that list. A lime line or ring shows where it lands; Esc cancels;
  the list scrolls near its edges. "Your order · sort by due" on a hand-ordered list or subtask list
  drops the order. Every move is a History row with Undo (`/events/{id}/revert`).
- **Touch**: swipe a row right = done; left = snooze, back tomorrow (Undo and Pick a day are in History) (the
  picker). A done row (Tasks with Done shown, Search, Claude's Finished) swipes left only: archive (`useSwipe` in `touch.tsx`). Past the threshold the reveal turns solid and the phone buzzes once.
- **Live updates**: `src/data/live.ts` keeps an `EventSource` on `/api/events` open while the page is
  visible. `tasks` events refetch `/api/tasks?all=true` with `If-None-Match`; `step` and `run` events update
  the jobs and any activity on screen. A dropped stream resumes by itself (Last-Event-ID); one the browser
  gave up on (401, a proxy error) or closed while the page was hidden is reopened with `?since=<cursor>`, so
  no step is missed. Windows on one device (the main one and any popped out) share one stream: the visible
  window holding the Web Lock `mt2.live-leader` opens it and relays every event on the `BroadcastChannel`
  `mt2.live`; when it is hidden or closed the next visible window takes over from the same cursor (design-panes
  F8; on a plain `http://` address, where browsers give no Web Locks, each window opens its own). While there is no stream, or a fetch just failed, it falls back to polling every 3 s
  (the list, `/api/runs` every 5 s, and `/activity?after=` for a job on screen that is going); with the
  stream up a 60 s poll stays as a net, and a full fetch every 5 min catches the day rolling over. The
  sidebar's connection dot says `Live · host` in its tooltip (`· polling` while falling back). Writes show at once (optimistic) and the
  server's answer replaces them.
- **Launch from outside** (MTD-hxxf9f): the manifest's shortcuts (`/?capture=me`, `/?capture=claude`) and share
  target (`/?share=1&title&text&url`) open the capture box; shared text becomes a draft, nothing is saved
  until Add/Claude (`web2/src/launch.ts`, docs/install.md).
- **Add from the address bar** (todo ntes): type `d/todo/buy milk` and it is saved as a task, as if typed in the
  Add box (typed terms work: `d/todo/clean toilets every:3w list:house`). The `d/` link passes `/buy%20milk`
  through; the server answers a page load at a path that is no file with the app (`AppFiles` in
  `server.py`; a missing script or `/api` route is still a 404) and the service worker already does; `launch.ts`
  takes the path (`lib/pathadd.ts`: a `?` or `#` typed in the text comes back, the app's own paths and `#/...`
  routes don't) and drops it from the address so a reload or Back adds nothing; `components/PathAdd.ts` saves it
  (through the outbox, so offline too) once Chrome shows the page (never from a prerender) and says Added.
  It goes to Claude as Enter in the box would (todo fe5d): with the button the box last sent with on that
  device (`magictodo.capture.last`, the ringed one), and with Claude where neither has been used yet
  (`lib/sendkind.ts` `pathKind`; the box itself still starts on Add there). It doesn't change that choice.
  `http://desktop/todo/...` (the fixed page) doesn't do this; `d/todo/...` does.
- **Chat from the address bar** (todo hjee): `d/chat` (or `d/c`, or `d/todo/chat`) opens a new chat with
  Claude; `d/chat/what's due today` opens it with those words in the box, not sent (Chrome's address bar
  re-offers old addresses, so a visit must never spend a turn). The short link (`life/devtools/shortlinks/links.txt`)
  goes to `<app>/chat/...`; `launch.ts` turns `/chat` into `#/chat` and `/chat/<text>` into `#/chat?text=<text>`
  (`lib/pathadd.ts` `chatPath`), which is also the direct in-app address. A task titled just "chat" can no longer
  be added from the address bar; "chat with mom" still can.
- **Offline** (MTD-khk7q7): every full list fetched is saved on the device (`localStorage` `mt2.snapshot`).
  MTD-94ue2k: the app opens at once, online or not: the service worker serves the cached shell and
  refreshes it in the background (stale-while-revalidate; a new build is picked up when the app is next
  hidden, or at once on a page just loaded), and the saved list is drawn first on every start, then replaced
  by the fresh one.
  When the server can't be reached (no network, or tailscale serve answering 502/503/504), the app shows
  that list ("Offline · list from 14:05 · changes are kept here") and keeps working. Task writes go
  through the **outbox** (`web2/src/data/outbox.ts`, IndexedDB `mt2`/`outbox`): tick, undo, Snooze and
  back, every task-page editor (notes, title, due, repeat, list, tags, Claude on/off), archive, Move to
  (another parent), add a subtask, capture, answering Claude when there is no session to resume. Each
  is stored on the device first, shown at once (its optimistic patch, or the whole new task) and kept
  across reloads; the bar and sidebar count them ("Offline · 3 changes saved here, sent when back"), and
  each row with one waiting shows a small cloud icon. They are sent in order, each with an `X-Todo-Op`
  id (the server applies an id once), whenever the server answers again; online they take the same
  path and simply go at once (an answer slower than 6 s is reported as kept on the device).
  - A tick sends when it was made (`at`), so the next due date counts from that day however late it
    arrives, and the due date it saw (`expect_due`): if the chore was ticked elsewhere meanwhile (Keep,
    voice, another device), the server refuses it rather than count it twice.
  - New tasks get their id on the device (`newTaskId`, the server's alphabet); the server keeps it
    unless taken, and later queued writes are pointed at the id it gave (`remapOp`).
  - Undo of a write still waiting drops it instead of sending both. An edit sends only the fields it
    changed, so fields changed elsewhere meanwhile are kept; the same field changed on both sides ends
    as the one sent last.
  - A queued write the server refuses (a 4xx: changed since, task gone) is shown in the red failure bar and in a
    bar ("A change made offline couldn't be applied", OK to dismiss); its change is dropped from view.
  - Chat messages wait too (todo xs4j): a new chat (sent with the id the app gave it, `POST /api/chats`
    `id`) and a message in a chat that has started (`POST /reply`) are queued like task writes and shown in
    the chat with "Waiting to send" until they reach the server. Incognito chats and messages with files
    still need the server.
  - Needs the server, so off while offline: replies to a job (not a chat), Stop, drag and
    keyboard hand order and "Sort by due", settings, Pebble tickets.
  - "Today" moves on by the days since the list was fetched, so a phone offline overnight is in today.
  - Every offline spell is logged on the device, uploaded when back (`POST /api/offline-events`), judged once a
    day for bug or not (`todo-offline.timer`, `todo offline analyze --pending`) and listed in Settings > Offline
    log with an "Analyze now" button (7 days): `docs/offline-log.md`; `todo offline` lists them.
  The service worker (`web2/sw.template.js`) keeps the shell so the installed app opens without the
  server: see `docs/install.md`.
- **Markdown** (notes, results, chat on both sides, Claude's message steps, ticket descriptions and comments,
  deliverables) is rendered by react-markdown with GFM (`web2/src/components/Markdown.tsx`): raw HTML is
  dropped, links are limited to http(s)/mailto/tel/relative (a `javascript:` link has no href), images
  are shown as "[image]" rather than loaded, links open in a new tab with `noopener`.
- **One Markdown viewer** (MTD-aztc61, `web2/src/components/MarkdownViewer.tsx`, `docs/markdown-viewer.md`):
  notes, Claude's results, ticket descriptions and comments, `.md` deliverables and attachments, and a
  project's docs all use it. A long text (over 1500 characters or 30 lines) gets **Open full**: a sheet
  with a **Raw** toggle and, for a doc with 3+ headings over ~2500 characters, an outline (a column beside
  the text when wide, a Contents fold on the phone). Relative `.md` links and `docs/x.md` in code open the
  project's doc in the same viewer: `?doc=<project key>:<path>[#heading]` on any screen (Back closes it).
  Text knows its project from the task's folder (`assignee_cwd` or the run's) or the ticket's project.
- **Maths** (todo rmv6): `$x$`, `$$x$$` (a block when alone on its line), `\(x\)` and `\[x\]` render with
  KaTeX. A `$` counts only Pandoc's way (`web2/src/lib/math.ts`: non-space inside both dollars, no digit
  right after the closing one), so "$5 and $10" or "$20-$30" stay prices; code is never touched. KaTeX is
  a lazy chunk (`assets/math-plugins.js`), fetched the first time a text has maths; its CSS is
  in `app.css`, woff2 fonts only, fetched per formula. `trust` is off (no `\href`); a formula KaTeX can't
  read shows as red source.
- **Task and ticket ids are links** (todo qx02) in all of that Markdown: "I've updated job d0qv" opens task
  d0qv, "MTD-akk44u" opens the ticket, in the same tab on the current screen (`web2/src/lib/refs.ts`). Only
  ids that exist count: a task in the app's store, a ticket in the Pebble view or with a prefix only one
  project uses (a closed one opens a pane saying it isn't open any more). A task id made of letters only
  ("fkff") needs a word before it that says it is one (task, job, todo, subtask, chat, parent, id; a run
  like "jobs fkff and gm9r" counts) or must be alone in `code`, so an English word never turns blue. Ids
  inside paths, file names, links and code blocks stay text. Plain-text spots (row titles, step one-liners)
  don't link yet.
- One theme, OLED black. URLs are hash routes: `#/today`, `#/all?list=house`, `#/claude`, `#/settings`,
  with `/t/<id>` for a task (`#/today/t/18zd`).

`tests/test_web.py` drives it in headless Chromium against a temp server (phone flows, Snooze, desktop
flows, Claude tab, Markdown safety, login, installability, the v1 cache being replaced, offline, and a
Claude job followed live: `FakeRun` writes a run's record and steps the way dispatch.py does, and the test
watches the card and the job page follow it, subtasks tick, a hand-back answered through `/reply` and the
reply turn finish, without a reload; the same with `/api/events` blocked, on polling; model and folder;
the keyboard map, the palette, multi-select with bulk done / snooze / move, mouse drag to reorder and
nest with Undo, and real touch swipes through CDP touch events).
The tests share one module-scoped server, so whatever one leaves behind is there for the next, in any
order (`-n 0` or parallel): add only `ZZ test ...` tasks and find them by name, undo settings and files
you set (`test_usage_meter` removes its usage file), wait for the state you assert rather than the first
sign of it ("Live · ..." also shows while still polling), and use the `fresh_server` fixture when a test
depends on the whole list, such as what fits on screen (MTD-z0tqz9).
A test that fails only in full runs on a loaded machine and passes alone is often a key or click sent before
the screen it is meant for is drawn: `MAGICTODO_TEST_CPU_THROTTLE=8` (or 20) slows every page that many times
(CDP CPU throttling) and brings such races out in a single test (MTD-5rs8yn: `/` pressed while the Claude view
was still up). Wait for the new screen, not just the URL, before the next key.
`web2/run shots` takes the screenshots in `docs/design-v2/` on a seeded temp server. The few that `tests/test_web.py`
takes itself (share-target, opens-at-once) go to a temp folder unless `MAGICTODO_REGEN_SHOTS=1`, so a
test run never dirties `docs/`. The v1 app (plain
JS) is in `_archive/web-v1/`.

## Keep mirror (`bin/todo-keep`)

**The To-do mirror was retired 2026-11-16** (Alex's decision, todo sxqc: no real use since setup). `MIRRORS`
in `magictodo/keepsync.py` holds only the housekeeper note; the `TODO` definition stays, and adding it back to
`MIRRORS` turns the mirror on again. On its first run after that change `retire_todo_note()` unpinned the old
note and retitled it "To-do (retired 2026-11-16: use the app, d/todo)" (once; `todo_retired` in
`keep-state.json`); its lines are untouched and it is never deleted. The rest of this section describes the
mirror as it worked, and still applies to the housekeeper note except where it says Alex's own list.

A pinned Keep checklist titled **To-do** holds what is due or overdue now for Alex, one line per task, in
tree order. Tasks given to Claude, and the subtasks under them (a run's steps), are left out: they are on the
app's Claude tab, and ticking one in Keep would complete it before Claude ran. A handed-back job is Alex's
again and shows (`views.alexs_due`, also used by `/api/summary`). Due subtasks are indented under their parent's line (Keep allows one level, so deeper
ones go under the top line). A due subtask whose parent isn't due reads `Fix the gate (in House)`.
`todo-keep.timer` runs `bin/todo-keep` every minute (a run is about 1 to 2 s).

What Alex does in Keep, and what happens:

| In Keep | Here |
|---|---|
| Tick a line | The task is completed (source `keep`; a repeating one is rescheduled from today), and the line is removed. |
| Edit a line's text | The task is retitled (the ` (in Parent)` suffix is ignored). |
| Add a line (typed, or "Hey Google, add ... to my To-do note") | Once its text has stayed the same for two runs at least 45 s apart, it is captured (saved as a task exactly as written, source `keep`, due today; see **Capture**) and removed; it comes back as one of our lines on a later run. |
| Add a line indented under a task's line | Captured as a subtask of that task. |
| Delete a line | Nothing: deleting is not completing, so the line comes back while the task is due. |

Changes elsewhere flow out: a task that becomes due gets a line, one completed, rescheduled or
archived elsewhere loses its line, and a rename elsewhere updates the line.

- Only the mirrored notes are touched (this one and **Housekeeper list**, below), and neither is
  ever deleted. Each is found by the id saved in `~/.local/share/magic-todo/keep-state.json`,
  else by title, else created.
- State, all in `~/.local/share/magic-todo/`: `keep-state.json` (note id; Keep item id -> task id;
  lines queued or still settling), `keep-cache.json` (gkeepapi's copy of Keep, so a run is one
  incremental sync instead of an 18 s full download; `todo-keep --full` ignores it), `keep.log`
  (one JSON line per run that changed something).
- Auth: gkeepapi with the google-keep skill's master token
  (`~/gdrive/life/devtools/keep/.master_token`). If login fails, nothing changes and Alex's phone
  is told once (again only after a run has succeeded). The repair is in
  `~/.claude/skills/google-keep/SKILL.md` (Auth). Any other error 30 runs in a row also notifies once.
- `bin/todo-keep --dry-run` prints each note's lines and what it should hold, changing nothing.
  Logs: `journalctl --user -u todo-keep`.

### The housekeeper's note

A second Keep checklist, **Housekeeper list**, mirrors list `housekeeper` (the same run, the same
timer; the notes are the `MIRRORS` table in `magictodo/keepsync.py`). Alex shares the note with
the housekeeper himself in the Keep app; nothing here shares it or messages anyone.

- **What it holds:** every open, not-hidden task in list `housekeeper`, due or not, subtasks
  indented under their parent. A repeating chore is hidden from the day it is done until it is
  next due, so a ticked chore leaves the note and comes back on its due day. A one-off with no
  due date stays until ticked. To give her a job: `todo add "..." --list housekeeper`, or pick
  that list in the app.
- **A tick** completes the task with source `housekeeper` (a repeating one restarts its interval
  from that day). An edited line retitles the task.
- **A line added there** becomes a plain task in list `housekeeper`, titled exactly as written, and
  comes back as a tickable line. It is never captured (no capture record, no due date).
- **Not in To-do:** housekeeper tasks are left out of the **To-do** note and of `/api/summary`
  (`views.alexs_due`), even when overdue. They show in the app under their list.
- The older plain-text Keep note titled "Housekeeper" is not used (a text note has no
  checkboxes) and is left as it was; its three lines are the subtasks of "Kitchen deep clean".
- State is under `"notes": {"housekeeper": ...}` in `keep-state.json`; log keys are prefixed
  `housekeeper.` in `keep.log`.

## Voice commands from the Keep "Claude" list (`bin/todo-voice`, `magictodo/voice.py`)

"Hey Google, add turn off the office lights to my Claude list" puts a line in the Keep checklist titled
`Claude`. `todo-voice` (systemd user service `todo-voice.service`, long-running, own gkeepapi session and
cache `keep-voice-cache.json`, so it never contends with the minute `todo-keep` timer) polls it every 5 s
(`MAGICTODO_VOICE_POLL`, backs off to 2 min on errors). For each new unchecked line (not `ZZ...`):
claim it in `voice-state.json` (never processed twice, even after a crash or an un-tick), try HA's matcher
(`/api/conversation/process`, `conversation.home_assistant`; `action_done`/`query_answer` = handled; questions skip it, `voice.is_question`, MTD-3pacnn), else
`claude -p --model sonnet` (plan quota, API key stripped; tools: `ha` and `todo` only, `bin/ha get|states|call`
keeps the token out of the prompt; long work becomes a task assigned to Claude), tick the line, push
"command -> result" to the phone, append to `voice.jsonl` (path, result, ms, cost) and a `claude_calls` row of
kind `voice`. Speaker reply: off by default; `MAGICTODO_VOICE_SPEAK=1` (+ `_ROOM`, `_VOLUME`) in the unit calls
`~/.claude/skills/speak/speak`. Tests: `tests/test_voice.py`. Details: `docs/voice.md`.

**HA Assist agent "Claude"** (MTD-vgtr9i). The same handling serves HA Assist: the custom component
`/home/you/homeassistant/custom_components/magictodo_conversation/` (in the HA repo) is a conversation agent,
entity `conversation.claude`, that POSTs each sentence to `POST /api/voice` (`{"text"}` -> `{speech, path, ok,
ms}`; `todo voice WORDS` does the same from a shell) and speaks the answer. No phone push (Assist shows and speaks
it); logged in `voice.jsonl` with `"via": "assist"`. Assist pipeline "Claude" uses it. `docs/voice.md` "HA Assist agent".

## Claude tasks (`bin/todo-dispatch`)

Assign a task to Claude (`todo add "..." --assign claude [--cwd DIR]`, `todo edit X --assign claude`,
the web editor, or by voice: "have Claude ..."). Within a second `todo-dispatch.path` (it watches
`~/.local/share/magic-todo/todo.changed`, which every committed task change rewrites) starts a poll, which starts a `claude -p` session on it; `todo-dispatch.timer`
(every 2 minutes) is the backstop. Up to `max_parallel` sessions (default 3) run at once, each in its own
unit `todo-dispatch-run-<task id>`; two tasks that share a working folder never run together (that, not
`max_parallel`, is what usually holds jobs: several jobs for one project run one after another). The app's
Claude screen says why each queued job waits (`waiting` in `GET /api/settings`, from `dispatch.wait_reasons`:
"Same folder as “X”", "Session limit: n of n Claude jobs running (Settings)", the quota hold or a runaway pause, the usage limit, a retry time). The app's
Settings page (gear, `GET/PUT /api/settings`) edits `max_parallel` and `model` in
`~/.config/magic-todo/dispatch.json`. `max_attempts` (crash retries, below) is API/file-only: it never limits
a working session, so Alex took it off the page (todo r0cq; his is 5). The poller's only AI call is routing (below).

**Waiting for a device.** Tags `needs-watch` and `needs-phone` on a Claude task, or on any ancestor, hold it
until that device is on adb (wireless debugging; `magictodo/devices.py` reads `adb devices -l`, only when some
candidate has such a tag; tests fake it with `MAGICTODO_ADB_DEVICES`). Both tags mean both devices. The
Queued reason says "Waiting for the watch on wireless debugging (adb)" and the app's pill says "Needs watch".
A task also held by a future `hide_until` waits for the date first. The poll runs `connect-watch/connect.sh`
detached (at most every 10 minutes) while a task waits for the watch, and the task starts within about 2
minutes of the device appearing. A job that must wait for a device queues its re-check with the tag, never
with a date.

- **CPU and memory budget** (todo hjhf). Every run unit (and every `todo-jobfire-*` job run) starts at Nice 10
  in `todoruns.slice` (`systemd/todoruns.slice`): all of them together, with their tests and builds, get at
  most 8 of the 12 cores, a fifth of a normal unit's share when the machine is busy, and 16 G of memory.
  `-n auto` in `pytest.ini` sizes the test pool to the free cores (4 at most inside a run). `docs/cpu-budget.md`.
- **What runs.** A task assigned to `claude`, open, not archived, not hidden (and not under a hidden or
  archived parent) whose current *cycle* (task id + last completion) has not run yet. Oldest first. A done
  parent does not stop it: a subtask given to Claude under a finished task is a follow-up (todo zbv7; it used
  to sit "queued" forever). A subtask with no folder runs in its nearest ancestor's folder (or the scratch
  folder an ancestor's run used), and its prompt names the parent (`todo show <parent>`).
- **Subtasks Alex adds go to Claude** (todo s66v). `ops.add` assigns a new subtask to `claude` when its parent
  is Claude's work (assigned to Claude, or under a task that is) and the add did not come from a run (source
  `claude`: a run's own steps stay plain, they are its progress bar). From the app, CLI, voice: all the same.
  Such a subtask waits while a Claude ancestor is queued or running (the app says "After “X”: that job may
  do it"): that run lists it in its prompt and may tick it. When the ancestor's run ends done, `finish_done`
  leaves open Claude subtasks open (`ops.complete(keep=...)`) instead of completing them with it, and they
  then run as follow-ups in its folder. It also leaves open subtasks that are hidden until a later day (a date
  or a one-shot timer brings them back, often by assigning them to Claude then; MTD-vql7id), with the subtasks
  between them and the parent (`dispatch.still_to_come`). The result ends with a line naming the open subtasks
  it ticked and the ones it left open (`subtasks_said`). Alex ticking the parent himself still completes
  everything under it (his explicit choice). Assigning a done task to Claude is refused (409 / exit 1, it would
  never start): `todo again` reopens and runs it.
- **Routing: which folder** (`magictodo/route.py`, MTD-2uvfvt, 2026-11-12). A top-level task given to Claude with no
  folder, that has never run, is routed once before its first run: the poll (before its state transaction, up to 4
  at once) asks `claude -p --model haiku` (`route_model`; no tools, empty folder, no settings or MCP; about 3 s and a
  tenth of a cent) to place it. It gets the title, tags and notes, the projects `pebble.py` knows (its index: the
  scan of `life/` for `.pebble/` plus folders added in Settings, without `life/` itself), each with the first prose
  line of its CLAUDE.md or README, and the `life/` areas with their subfolder names. It answers:
  - **existing** (a project, an area, or an area's subfolder, like `pets/rosie`): the task's folder
    (`assignee_cwd`) is set to it, with a note `[date Claude] Runs in life/X (picked by the dispatcher: why).
    Change the folder to run it somewhere else.` The run starts there, so that project's CLAUDE.md loads, and its
    prompt says the dispatcher chose the folder.
  - **new** (clearly multi-session work nothing covers): a note says so, and the first run (in the scratch folder)
    is told to follow the start-project skill's steps 1 to 5 (location, repo + Pebble, CLAUDE.md, root `Plan:`
    ticket, commit), record the folder with `todo edit ID --cwd`, then plan the project itself on its own model
    (the root ticket's job: CLAUDE.md `## Plan`, the tickets, close the root ticket) and keep working the tickets
    until the task is delivered, in the same run, a subagent per ticket where useful. Step 6 (relaunch on Fable)
    is skipped: it needs a tmux pane (`handoff.sh` refuses without `TMUX_PANE`). It ends `needs-alex` only for
    a real decision, login or physical step, never to have Alex paste or run a command (Alex, q02h,
    2026-11-13). Retries of that first cycle keep the instructions (and carry on from a project already made).
  - **none** (a one-off errand, purchase, booking, question, research): nothing changes; the scratch folder.

  Titles and notes are never rewritten (capture tidying was removed, njqt): routing only adds that one note.
  The decision is kept in the dispatch state (`meta` key `dispatch.routes`, `{task id: {decision, folder, rel,
  reason, model, cost, at, error}}`), so a task is never routed twice: giving it back to Claude keeps the folder,
  and if Alex cleared the folder it runs in scratch. A task with a folder, a subtask, or one that already ran is
  never routed. A failed or nonsense answer (a folder that wasn't offered) counts as **none** with an `error`,
  and is logged (`journalctl --user -u todo-dispatch`, lines `route <id> ...`); the task runs in scratch at
  once. While the plan's usage limit blocks runs, nothing is routed. If Alex changes the task while the router
  is deciding (a folder of his own, taken back), the answer is recorded but not applied. `"route": false`
  in `dispatch.json` turns it off. Routing a sample of 9 tasks on haiku (2026-11-12) got every one right.
  A task whose own list is a project's list (UI 20: a list with a folder is a project, key as in Pebble's index)
  is routed to that project at once, with no claude call (`route.list_folder`; reason "its list X is this project").
  **Chats are never left in scratch** (todo pq1p, 2026-11-27; `docs/chat.md` "Topic folders"). A chat gets its
  own prompt (`route.CHAT_PROMPT`, metrics kind `route-chat`) whose only answers are **existing** (the most
  specific folder for its topic) and **topic**: a new topic folder (`life/<area>/<name>` or a new area, 1 to 3
  levels, at most 2 new, lower-case-hyphen names, never inside a project) that `topics.make` creates on first use
  with a short CLAUDE.md and an empty `.pebble/` (so the app lists it as a project and the router reuses it).
  A topic folder that is already on disk is used as an existing one. An unusable answer is asked once more;
  only a second failure leaves a chat in scratch, and the poll's sweep tries it once more later. A chat about a
  task that ran in scratch no longer inherits that scratch folder (it is routed; it still forks that session).
  The poll also no longer starts a task made while it was routing (the race that put jj47, r5qn, 6rqh, erps
  and 3spf in scratch): it waits for the next poll's routing. Jobs keep **none** (one-off errands still run in
  scratch): one job per folder would make errands queue behind each other in a shared topic folder, and a
  job's deliverables already go to the right `life/` folder by its prompt's rules.
  **Moving chats** (`magictodo/chatmove.py`): `todo chat --refile ID|all [--into FOLDER] [--dry-run]
  [--archived]` routes each chat still in a scratch folder (or takes FOLDER), copies the scratch files to
  `<folder>/chats/<id>/` (not venv/node_modules/caches; a scratch folder over 200 MB stays put), moves its
  sessions' transcripts (`~/.claude/projects/<slug>/<session>.jsonl` and the `<session>/` folder) to the new
  folder's slug, and sets the runs' `cwd` and the task's folder, with a note. Never while a turn runs or a message
  waits (checked inside the state transaction). The scratch folder is kept. `--into` also moves a chat this
  refiled before. Each poll (`chatmove.sweep`, `"chat_refile": false` turns it off) refiles one idle open chat
  still in scratch (walkie-talkie chats are never routed up front, so they land here after their first turn),
  and makes a chat whose folder Alex changed (the chat header's folder, `todo edit --cwd`) take its
  conversation along before its next turn (`chatmove.follow`; a reply resumes in the run's cwd otherwise).
  Backfill 2026-11-27: all 65 scratch chats (60 open, 5 archived) moved, $0.06 of haiku.
  **Risk:** a routed run works in a real project folder (edits, commits, `pb`) and may meet an interactive
  session Alex has open there. The dispatcher only keeps *dispatch* runs apart; nothing detects his own
  sessions. Project CLAUDE.md rules (commit only your own changes, leave others' work alone) are the guard;
  move the task to another folder (or give it a scratch folder) if that matters.
- **Several at once.** Up to `max_parallel` (3) runs, each in its own transient unit
  `todo-dispatch-run-<task id>`. The rest wait until one finishes (Alex has it at 8).
- **Several in one project** (`magictodo/share.py`, `docs/parallel-jobs.md`, todo ykvn). What a run holds is
  its folder's Sapling **repo root** (two tasks in subfolders of one repo don't run together in it), else the
  folder. The first job in a project runs in the project's own folder. When that is busy and the repo root has
  a committed `.todo-parallel.json` (`{"max": 3, "links": [...], "copies": [...], "after_land": "...",
  "env": {...}}`), the next one, up to `max` at once, runs in a **Sapling share**: its own working copy at
  `~/.local/share/magic-todo/shares/<project>/<task id>/` (outside Drive; same commit store, made in about
  2 s), with `links` symlinked from the main copy (venv, node_modules; links and `copies` are kept out of the
  share's `sl status` by its own ignore file, `.sl/share-ignore`), a `pb` shim that works on the main
  copy's tickets (when called from inside a share, in the same subfolder, for a nested `.pebble`; from any other
  folder it runs `pb` there), the main copy's repo config and commit hooks (`%include` of its `.sl/config`),
  the main folder's Claude memory, `env` (`{task}` and `{share}` expand; per-task build dirs), its own code
  first on `PYTHONPATH` (or the `env`'s `PYTHONPATH`, for venvs that are editable installs of the main copy),
  and a prompt paragraph saying where it is. A task that ran in a share goes back
  to it (retries, resumes, replies; a clean, landed share first moves to main's current commit). Tasks tagged
  `needs-phone`/`needs-watch` never go to a share. Without the file a project keeps one job at a time; the
  app's Queued row says "Same folder as …" or "Project busy: N of max jobs running".
  **Landing:** every poll, each share run that has ended gets its commits put on the main copy under a
  per-project lock: rebase onto main's `.` in the share (uncommitted leftovers shelved meanwhile), then
  `sl goto` in the main copy, a fast-forward only. A rebase conflict is aborted and a reply is queued to the
  same session ("rebase and resolve; rebuild web2/dist"); so is a rebase a commit hook refuses or that runs
  past `land_timeout` (default 120 s; the rebase runs the hooks with the share's `env`); it lands again when that ends. Committed build
  output named under `built` in `.todo-parallel.json` (magic-todo: `web2/dist/` from `web2/`) is the
  exception (MTD-0ftmgt): when both sides touched it, conflicts only there take main's side, and after the
  rebase the land runs its build (`web2/run build`) in the share and amends the result into the job's last
  commit, so `dist` always matches the merged sources; only a build failure goes back to the session. Uncommitted edits in
  the main copy to files the commits change: nothing is touched, retried every poll, and after a day a note
  on the task names the files. After a land the repo's `after_land` runs in the main copy with
  `MTD_LANDED_FILES` (magic-todo: `bin/after-land` restarts `magic-todo`/`todo-voice` (and installs/restarts `todo-whisper` when `bin/todo-whisper` or its unit change) when `magictodo/`
  changed). Each land is a step on the run ("Landed 2 commits on the main copy: ..."), and `land` on the run
  record. Opted in: magic-todo (`max` 3), piano, noisedose, dense-face, and (MTD-qnvq1a) finance/ledger/beancount,
  life-timeline, themotte, booksync (each `max` 2; choices in `docs/parallel-jobs.md` "Opted in").
- **Read-only beside a busy folder** (`magictodo/readonly.py`, `docs/concurrency.md`, todo mt9v). A task
  waiting on a busy folder that only reads (a question, a status check, research) runs now in the main
  folder beside the job holding it, up to `readonly_per_folder` (2) per folder; so does a read-only subtask
  added under a job that is already running. Tag `readonly` puts a task in the lane, tag `writes` keeps it
  out; otherwise one haiku judgment (`coord-readonly`) per task version decides, asked only when it
  contends. The run gets permission deny rules (no Edit/Write/NotebookEdit under the root, no sl/git
  command that changes a working copy; `todo` and `pb` still work) and runs in bubblewrap with the folder
  read-only, so shell writes there fail too (`readonly_sandbox=off` drops that; MTD-riuem8). A run that finds it must change files ends `STATUS: needs-write <what>`: it is queued
  again as an ordinary job (no attempt used) and resumes the same session once it holds the folder. A
  reply makes it an ordinary writer. Kill switch `todo settings readonly_lane=off`.
- **No daily cap; one quota owner.** `magictodo/quota.py` (`docs/quota.md`, todo cpbz) decides for every
  launch (tasks, backlog tickets, job runs, chats, routing): nothing starts while out of usage; managed work
  stops starting at 90% of the weekly plan (the last 10% is Alex's); a task root over $90 in total or $55
  in 3 h, or a job over $36 in 24 h, is paused and Alex asked once on the phone (approve or stop; `todo
  quota`). Replies, chats, tag `now` and `todo job run NAME --now` are exempt from the reserve and the
  pause. The weekly pace (`magictodo/pace.py`; keys `pace_enabled`, `pace_margin_pts` (5), `pace_free_h`
  (12), `pace_stale_h` (3), `pace_reset_day` (`wed`), `pace_reset_time` (`02:00`), `pace_tz` in
  `~/.config/magic-todo/dispatch.json`) is display-only: shown in the app and `todo usage`, never an input to any decision (todo 9f01). Other keys:
  `max_attempts` (3), `max_runtime` (`2h`), `retry_after_min` (15), `model` (null = Claude's default),
  `permission_mode` (`bypassPermissions`), `route` (true), `route_model` (`haiku`), `compact_window` (200000).
- **Short sessions (todo v9wm).** Every unattended session (tasks, replies, jobs) runs with
  `CLAUDE_CODE_AUTO_COMPACT_WINDOW` = `compact_window` (200k tokens; 0 = Claude's default; a value already in the
  environment wins), so it compacts there instead of at Opus's 1M window: before this, runs reached 375k tokens
  without ever compacting, and every turn re-reads the whole context (one 37-turn reply to a 375k session cost
  $15.89 API-equivalent). The prompt (dispatch's and a job's footer: `runner.LEAN`) also tells the session to keep
  its own context small: wide reading, searching and mechanical edits go to subagents on cheaper models. Each
  session's peak context, compactions and subagents are in **Metrics** and on its result step
  (`peak_context`, `compactions`, `subagents`).
  **Reviewed 2026-11-21 after a week (MTD-4iubud): kept at 200k.** The window holds: 942 runs, replies and
  send-backs ran with it, none went past about 172k tokens (before it, 7 ran over 200k and one reached 375k),
  and 54 runs compacted, each at about 167k down to 15k to 20k tokens. Long Opus runs (60 turns or more) read
  25% less cache per turn (87k, down from 116k). Their cost per turn stayed flat ($0.047, was $0.048) because
  output and the compaction itself make up the difference. None of the 6 compacted runs read step by step
  (hfdm, cpbz with two compactions, 2gsq, 5x7h, m512, yp04) lost the thread or dropped an instruction: all
  kept ticking subtasks and committing, and all ended with `STATUS:`. The only cost was a few greps to find
  their place again. 51 of the 54 compacted runs ended `done` and none failed. No session hit "Autocompact
  is thrashing" (the only matches in `dispatch/logs/` are v9wm's own test and prompts that quote the phrase).
  Not lowered to 150k: compacting more often adds more of that re-orientation for a small cache saving. Not
  raised: going over 200k is exactly where the cost per turn climbed.
  **Re-measured 2026-11-27 (todo xqpg): still 200k.** Per-turn cost by context size: only 10% of
  session cost is at 140k+. Claude compacts at the window minus ~33k, and the next turn after a
  compaction is at ~48k (the 15k to 20k above is the compaction's `postTokens`, before the system
  prefix and re-attached files), so 120k would add ~417 compactions a week and cost ~10% more, 100k
  ~45% more. Numbers and method: docs/quota.md "Context size", `tools/context_cost.py`.
- **The session.** Runs in `assignee_cwd` (which routing may have set), or `~/.local/share/magic-todo/work/<task id>/` (made on
  demand), with normal permissions. The prompt has the title (with its parents), due/repeat/tags, notes and
  subtasks, and says it can use `bin/todo` (full path; writes are logged with source `claude`). It tells
  Claude to break the job into 2 to 7 subtasks under its own task first (`todo add "<step>" --parent ID`,
  or work through the subtasks already there) and tick each as it finishes (`todo done <id>`): they are
  the job's progress bar in the app. Completing the task ticks any left open; a hand-back leaves them as
  they are. Model: Claude's default unless the task has a tag `model:sonnet`, `model:haiku`,
  `model:opus` or `model:fable`. Effort: Claude's own (`~/.claude/settings.json`, per model) unless
  the task has a tag `effort:low|medium|high|xhigh|max` (or dispatch.json sets `effort`); a reply keeps
  the run's effort. The prompt sends hard planning to one Fable subagent and nothing else to Fable;
  a new project's root `Plan:` ticket is done that way (docs/orchestrator.md). `ANTHROPIC_API_KEY` is stripped (Max plan), the token comes from `~/.config/claude/oauth-token`,
  and `CLAUDE_CODE_PRINT_BG_WAIT_CEILING_MS=0` lets background subagents finish.
- **The result.** Claude's last line is `STATUS: done` or `STATUS: needs-alex`. The rest of its final
  message goes into `assignee_result` and is appended to the notes as `[date Claude] ...`.
  - done: the task is completed. A repeating task rolls forward and keeps its assignee, so
    "every week, Claude checks X" runs again when it is next due.
  - needs-alex: the task stays open, assignee goes to none, tag `needs-alex`.
    Assign it to Claude again (after adding what it needed to the notes) and it runs again; the tag is removed.
  - no status line: the session is resumed once (`--resume`, same turn) asking only for the line; if it
    still gives none, handed back as needs-alex. (`STATUS: blocked` is handed back the same way.)
  - yours (watch captures only; a task whose `capture.source` is `watch` gets one more prompt paragraph: it
    was dictated, may be misheard, read it for what he meant): the words are Alex's own to-do. Claude
    retitles it and sets due/repeat/list with `todo edit`, then ends `STATUS: yours`. The task stays open,
    assignee none, no `needs-alex`; the run is recorded `done` with `outcome: yours`; the result goes to the
    notes as usual; the phone gets one quiet "Filed for you: <title>" (no Reply button). `capture.text` keeps
    the original words. If Claude can't tell what he meant it leaves the words alone and ends the same way.
  - Refused tool calls (deny rules, a guard's `REFUSED`, `<sandbox_violations>`) are stored on the run
    (`refusals`, `refusal_count`, one `error` step); a done run with any gets `warning` on its record.
  - Either way Alex's phone gets "Claude did: <title>" or "Claude needs you: <title>" with the first line.
    One notification per task (tag `magictodo-job-<id>`, a later push replaces it); a tap opens the task's page
    in the app (`#/claude/t/<id>`). "Needs you" has **Reply** (text input; on the watch, voice or keyboard if
    Wear OS offers it) which sends the text to `POST /api/tasks/<id>/reply`, and **Open**; "did" has the same
    **Reply** (a follow-up question or more to do, todo epgv), **Read** and **Open**. HA's automation `magictodo_claude_notification_action` handles the buttons (`docs/ha.md`).
- **Coordinator: review** (`magictodo/coordinator.py`, MTD-vxqobm; design in `docs/orchestrator.md` "Build plan").
  When a run or a reply ends `STATUS: done` and the settle would complete the task, `runner.review_done` asks
  one `claude -p` (`coord_model` haiku, `--effort` `coord_effort` low, no tools, one turn, empty folder, through
  `route.ask`; metrics kind `coord-review`; at most `coord_timeout` 90 s) inside the run's unit, before the
  settle. It sees a digest of at most 12,000 characters: the task (title path, tags, due, notes, subtasks with
  ticks), facts Python collects from the run's steps (attempt, model, minutes, tool calls by tool, files
  written, the last 15 shell commands, failed and refused calls, artifacts, subtasks left open) and the final
  message. It cannot open files, so it accepts unless the message or those facts show the task is not done. It
  never judges code quality. Verdicts:
  - `accept`: settled as today (completed).
  - `send_back`: the same session is resumed at once with the reviewer's message (`REVIEW_PROMPT`: finish it, or
    say with evidence why the reviewer is wrong; log stem `<stem>-review<n>`, metrics kind `sendback`). Its new
    `done` is reviewed again; once the `coord_review_rounds` (1) send-backs are used up it is offered
    `follow_up` instead, and a send-back then counts as one. A resumed turn that fails or gives no status
    line is a `follow_up` on the first result.
  - `follow_up` (todo f4nq): accepted (completed), with "**Review:** Accepted with a caveat: <reason>. Follow-up
    <id> filed for Claude: <what is missing>" at the end of the result, and that as an open subtask
    "Follow-up: <title>" for Claude in the same folder (tag `review-followup`; `finish_done` keeps it open
    and it runs next). A follow-up task's own review never files another (accept with the caveat).
  - `alex`: handed back (`needs-alex`), the phone's first line "Review: <reason>", the result in the notes.
    Only for what Alex himself must do (his hands or phone, a login only he has, money, something
    binding or irreversible, a message to someone); never a design or wording choice (runner.DECIDE).
  Each verdict is a `text` step in the run's feed ("Review: accepted. ...", "Review: sent back. ...", "Review:
  needs Alex. ...", "Review (shadow): ...", `data.review`) and is kept on the run record (`reviews`, the last 5:
  at, model, verdict, reason, message, cost, error, shadow, round). Keys in `dispatch.json`: `coordinator` (true;
  false = no coordinator calls at all), `coord_review` (`on` / `shadow` / `off`, true/false accepted; **default
  `on`**; `shadow` calls and records but never applies; an unknown value counts as `shadow`),
  `coord_review_rounds`, `coord_model` (**default `haiku`**), `coord_effort`, `coord_timeout`. Both defaults
  come from the MTD-5b74n7 replay (`docs/orchestrator.md` "Replay result": tuned prompt, 0 wrong rejections of
  20 on sonnet, haiku the same 20 verdicts at about $0.0008 a call against $0.015). Not reviewed: jobs, follow-ups on a finished task, `STATUS: yours`,
  chats, tasks tagged `noreview`, "Gave up after N attempts" hand-backs.
  **In the app** (MTD-hw6kd1): a review step is a line of its own in the conversation and in the run's
  timeline (shield icon, "Review"; quiet for accepted, shadow or a failed review, Claude's colour for sent
  back / follow-up with the message to Claude folding when long, the "today" colour for needs you; shadow
  says "(not applied)"). It is never Claude's words or the run's live line (`store.last_steps` and the
  app's live step skip it). The send-back turn starts with a `start` step "Continuing after review"
  (`data.after_review`: its round; the coordinator's per-attempt step slicing ignores it). Settings > Claude
  jobs has two switches, also `todo settings coord_review=on|shadow|off` and `coord_intake=size|split|off`:
  "Review Claude's results before ticking them" (on = `on`, off = `off`; `shadow` shows as off with a
  word saying so) and "Size new tasks" (on = `size`; a hand-set `split` shows as on and is left alone).
  **Hand-backs** (MTD-eoblin): a run or reply ending `STATUS: needs-alex`, or with no status line even after the
  one resume, is reviewed too (`coordinator.HANDBACK_PROMPT`, its own system prompt; key `coord_handback`, default
  true). `alex`: handed back as before with the worker's own message (a real ask: hands, phone, a login, money,
  binding or irreversible, contacting someone, public exposure, Google account or Assistant settings, what the
  project reserves for Alex, or a breakage). `send_back`: resumed once with the message plus
  `runner.HANDBACK_NUDGE` ("decide with your recommended default and finish"); its next ending is reviewed again,
  and past the send-backs a hand-back becomes `follow_up` (settled done, Claude subtask). `accept`: the work is
  done and the ask is already with Alex elsewhere (an `Ask Alex:` ticket): settled done with "**Review:** Settled
  done: <reason>". A failed call keeps the hand-back. Feed steps read "Review of the hand-back: ...", records
  carry `handback: true`. Replay: `... replay handback`. Fallback: a call that times out, fails, hits the usage limit or answers
  nonsense counts as `accept` with the `error` kept, so the review can never lose or complete a task by itself.
  Stop during a send-back turn stops the run as usual.
  **Replay** (read-only tuning): `venv/bin/python -m magictodo.coordinator replay review [--last 20] [--model
  sonnet] [--effort low] [--keys K1,K2] [--json FILE]` (or `replay handback`: past `handed_back` runs whose turn
  ended needs-alex or with no status line, through the hand-back review) copies the live `todo.db` to a temp dir (SQLite backup
  API, read-only source) and reviews the last N dispatched runs that ended done (not jobs), rebuilding each
  digest from the run record, that attempt's steps, its final message (the `result` step) and the task and
  subtasks as they were when it ended (later events rewound). It prints one row per run (task, verdict,
  reason, cost, seconds, and whether Alex followed up: replied, ran again or reopened) and the totals. It
  never writes tasks, runs or steps; its calls are metrics kind `coord-replay`.
- **Coordinator: intake** (`coordinator.intake`, `dispatch.intake_new`, MTD-oex446; `docs/orchestrator.md`). When `coord_intake` is `size`, a new
  top-level Claude task that has never run is sized once, right after routing, in the poll before its state
  transaction (up to 4 calls at once, `coord_model` haiku, `coord_effort` low, no tools, metrics kind
  `coord-intake` with the task and its folder; at most `coord_timeout` 90 s). The call sees at most 12,000
  characters: the task (title, tags, notes to 2000, attachment names), the folder with its one-line summary or
  "scratch: a one-off" and the routing reason, up to 10 other open Claude tasks there (running, queued,
  needs Alex), and the last 5 finished runs there (model, minutes, API-equivalent cost). It answers
  `{"action": "run", "size": "trivial" | "routine" | "hard", "reason": ...}`, or a split when that is offered
  (next items). **trivial** (a lookup, a quick question, one small
  edit, a to-do change, a status check) adds tags `model:sonnet` and `effort:low` and a dated note "Sized as
  small ... Remove the model:/effort: tags to run it on the default."; **routine** (todo 6fn9: small or mechanical
  edits, research summaries, ops) adds `model:sonnet` and a "Sized as routine" note while `task_model` is
  `auto` (the default); **hard** (was normal; design, debugging, multi-file, money, legal or health, or
  unsure) writes nothing and runs on the default. The pick, Sonnet for chats, and the escalation to Opus
  (a failed Sonnet run, or one ending `STATUS: needs-opus <why>`, which resumes the same session on Opus):
  `docs/quota.md` "Tasks and chats", `magictodo/taskmodel.py`. Not sized
  (no call, a record with `skipped`): a task with a `model:` or `effort:` tag, a watch capture, a task routed
  to "new project". The decision is kept in the dispatch state `intake[<task id>]` (at, model, action, size,
  reason, cost, error, applied) and made once. It is not applied if the task meanwhile went to someone else,
  was run, or got a `model:`/`effort:` tag. A failed, slow or unreadable call is run/hard with the `error`
  kept: the task runs as before. Keys: `coordinator` (false: no calls) and `coord_intake` (`size` / `off`; **default `off`**: the first replay found too few trivial tasks, see
  `docs/orchestrator.md` "Replay result"). **Replay:** `venv/bin/python -m magictodo.coordinator replay intake [--last 30] [--model haiku]
  [--effort low] [--json FILE]` sizes the last N top-level Claude tasks that ran (read-only, copy of the db,
  kind `coord-replay`) and prints the verdict beside the run's real model, minutes, tool calls, subagents and cost.
- **Coordinator: split** (`dispatch.intake_actions`, `apply_split`, `split_holds`, MTD-jc4sr2; off by default).
  The intake call may also answer `{"action": "split", "independent": true | false, "reason": ..., "subtasks":
  [{"title", "notes", "size": "trivial" | "routine" | "hard"}, ...]}`: 2 to 6 parts in the order they must run, each doable
  by a fresh session that sees only the parent task, its own title and notes, and the earlier parts' results.
  It is offered when `coord_intake` is `split` (which also sizes), or for a task tagged `split` (Alex opting
  one task in; this works even while `coord_intake` is `off`, when only tagged tasks get an intake call, but
  not when the coordinator is off), and never for a task with open
  subtasks of its own or a repeating one (`can_split`). The prompt then says to split only clearly separable
  work (different deliverables, or pieces of over about 30 minutes each), and the digest adds the project's
  `pb ready` titles (up to 10, from the app's ticket cache `pebble-cache.json` via `pebble.cached_tickets`, no
  pb call) and the first 1500 characters of the folder's Claude auto-memory `MEMORY.md`. An answer with fewer
  than 2 or more than 6 parts, an empty title or one over 200 characters, or a split that was not offered, is
  run/normal. **Applied** in one transaction (source `claude`), with the sizing guard (still Claude's,
  top-level, never run, no `model:`/`effort:` tag) plus split still allowed: each part is a subtask assigned
  to Claude with its notes and, for `trivial`, `model:sonnet` `effort:low`; the parent gets "[date Claude]
  Split into N parts that run one after another, then this task runs last to check the whole (reason). To run
  it as one job instead, archive the parts."; a task with no folder gets its scratch folder
  (`work/<id>`) now, so every part runs there (`task_cwd`). The record `intake[<id>]` gains `kind: "split"`,
  `children` (part ids in run order) and `independent`.
  **Scheduling** (`split_holds`, from the live tasks and `children`, applied in `candidates` before the
  subtask hold so a held parent never counts as queued there): the parent waits while any part is open and
  not archived, whoever has it; a part waits while an earlier part is open and not archived. So the parts
  run one after another (one folder, one at a time) and the parent runs last, through the normal path
  (reviewed and completed like any run). **Side by side** (`split_parallel`, MTD-qvq3ds): when the record
  says `independent` and the part's folder is in a repo opted in to parallel jobs (`.todo-parallel.json`,
  max >= 2; README "Several in one project"), the earlier-part hold is dropped: the parts are candidates
  together and `max_parallel`, the repo's share cap and quota decide how many start (the first in the main
  copy, the rest in shares); the parent still waits for all of them. A dependent split, a plan, a scratch
  folder or a repo without the file keeps the order. The parent's note then says "run side by side" and a
  part's prompt says other parts may be running now, without the earlier-results line. A part handed back to Alex holds the parent until he answers,
  completes or archives it; archiving all the parts makes it one job again. `wait_reasons`: the parent "After
  its N parts (k left)" or "Waiting on “<part>”: it needs you"; a later part "After “<earlier part>”".
  **Prompts:** a part's says "Part k of N ... Do only this part." and names the earlier parts (`todo show
  <id>` has each result); the parent's lists each done part with its result (`assignee_result`, first 1200
  characters) under its line and says the parts ran as their own sessions: do not redo them, check that
  together they did what the task asks, do only what is left, report the whole briefly. All gates are
  unchanged: `max_parallel`, quota.py's gate, retries, Stop, one run per folder; a part that runs out
  of attempts is handed back and the parent waits. Turn it on with `"coord_intake": "split"` in `dispatch.json`
  (tried for a week from 2026-11-19, MTD-lzci3z: haiku split nothing in 74 offers, so it is back to `size`;
  `docs/orchestrator.md` "Split trial"). A task tagged `split` is still offered it. Under the global
  mode a `backlog` task (one Pebble ticket) is only sized, never split, unless it is tagged `split` too.
- **Coordinator: plan first** (`dispatch.apply_plan`, `PLAN_PARENT`, MTD-qlekld; off by default). A plan is a split with one
  part. The intake call may also answer `{"action": "plan", "reason": ...}` for work that needs real design before
  anyone starts (a new system or architecture, or a job that must first be broken into many tickets), never for
  what a worker can just begin; the prompt says Fable is the scarce quota and "when unsure, run". It is offered when
  the config key `coord_plan` is true, or for a task tagged `plan` (this works even while `coord_intake` is `off`,
  when only tasks tagged `split` or `plan` get a call, but not when `coordinator` is false), and under the same
  conditions as a split (`can_split`: no open subtasks of its own, no repeat); a task with a `model:`/`effort:`
  tag still gets no call. When both split and plan are allowed, both are offered. **Applied** like a split
  (same guards): one subtask "Plan: <task title>" assigned to Claude with tags `model:fable` `effort:high` (so its
  run is `claude --model fable --effort high`; `fable` is one of `MODELS`) and notes telling it to write the plan
  (decisions, steps in order, files to touch, what done looks like) in its final message and, in a Pebble project,
  as tickets or docs the way that project's CLAUDE.md says, and to do none of the work. The task gets "[date
  Claude] Planning first on Fable (reason); this task runs after the plan. Archive the Plan subtask to skip it."
  The record `intake[<id>]` has `kind: "plan"` and `children: [<plan subtask id>]`, so `split_holds` makes the
  task wait for it (and archiving the Plan subtask releases it). The task's prompt then lists the plan's result
  under the subtask and says: a Fable session already planned this, carry the plan out, do not start another Fable
  subagent for planning (the split wording "do only what is left" is not used). The Plan run is an ordinary run on
  model fable: `todo metrics claude --by model` shows its cost. Turn it on with `"coord_plan": true` in
  `dispatch.json`, or tag a task `plan`.
- **Coordinator: follow-through** (`dispatch.followup_new`, `coordinator.followup`, MTD-zp8btv). When
  `coord_followup` is on (**the default** since the live try, docs/orchestrator.md; switch "Follow up answered
  Ask Alex tickets" in Settings > Claude jobs, or `todo settings coord_followup=on|off`, MTD-t7svgo; a
  hand-set true/false still works), each poll reads `pebble.answered` for every project in the
  Pebble index (the app's cached scan plus folders added by hand, hidden ones left out; no pb call; a project
  whose `.pebble/` has not changed since all its answers were handled is not re-read). Each answered `Ask
  Alex:` ticket is handled once, keyed `<project>:<ticket>` in dispatch state `followups`. An answer that a
  managed job of the project should pick up (`jobtrig.answer_owner`) or the backlog worker should (backlog
  `on` and the project enabled; a ZZ test ticket only where the backlog was set on by hand) is theirs for 2
  hours (`FOLLOWUP_GRACE_H`): no call, no record. Still answered after that, it gets the call, which is told who
  was expected to pick it up (on 2026-11-19 the backlog judge was holding every answered Ask Alex, and answers
  had sat 3 to 8 days). An answer over 7 days old gets no call and a record with `skipped` (switching it on
  never replays old answers). Otherwise one call (kind `coord-followup`, `coord_model` at `coord_effort`, no tools; at most 3 a poll, the
  rest next poll) sees the ticket (title, description up to 2,000 characters, Alex's answer), the tickets
  waiting on it (from the app's ticket cache) and the open Claude tasks in that project, and answers
  `{"action": "task", "title", "notes", "size": "trivial"|"normal", "reason"}` or `{"action": "none",
  "reason"}` (an open task already covers it, or the answer needs no work). **task** adds a top-level to-do
  assigned to Claude in the project folder, tagged `model:sonnet` `effort:low` when trivial, its notes the
  call's notes plus "Alex's answer: ..." and "From Ask Alex ticket <id> (answered <date>)." (a ZZ test
  ticket's task is titled "ZZ test ..."); its `intake` record is filled in so it is not sized again. The
  Pebble ticket is never touched: the run closes or updates it as its project's CLAUDE.md says. A failed call
  or bad JSON adds nothing, keeps the error in the record and is not retried; the ticket stays in the app's
  "answered, not picked up" list.
- **Failures.** A run that crashes or errors is retried with backoff: `retry_after_min` (15) after the
  first failure, 4x that (1 h) after the second, 16x (4 h) after a third if `max_attempts` allows; a run whose unit died without a
  result (reboot, kill, `max_runtime`) is marked interrupted and retried at the next poll. After `max_attempts` such runs (3 by default) it is handed back as above.
  Only crashes, errors and kills count: a session that ends normally, or waits on the usage limit, uses no try.
  An interruption after the machine booted (`/proc/stat` btime later than the run's start) is a reboot and
  uses no try either, up to 5 times per run (then it counts like a kill).
- **Launch faults** (chat 6dbs). A launch puts `claude_started: null` on the run record and the runner fills it
  in just before claude starts. A unit that dies while it is still null died in the dispatcher's own code,
  environment or store, not in the job: `dispatch.launch_fault` marks it interrupted with `launch_fault`,
  uses no try, never hands it back, and retries after 1, 2, 4 ... 30 minutes (`retry_at`; the app's Queued row
  says "Could not start (the dispatcher's fault ...)"). The step and the log line (`LAUNCH FAULT`) carry the
  unit's last journal error. 3 faults within an hour send one phone alert for the dispatcher (at most every 6 h),
  none per job.
- **Resume, not restart.** A rerun after an interruption or a usage-limit block continues the earlier
  session (`claude -p --resume <session id>`, record field `resumed_from`) with a short "you were cut off,
  check your subtasks and files, carry on" prompt (`CONTINUE_PROMPT`), when the session's transcript is still in
  `~/.claude/projects/*/<id>.jsonl`. No session or transcript: a fresh run with the full prompt, as before. If
  the resumed launch can't load the session (`resume_failed` on the record) the next attempt is fresh.
- **The usage limit.** A run that fails on the plan's limit (a `rate_limit_event` with status `rejected`, or
  "usage limit" / "hit your limit" in the error) is `blocked` with `quota_until` (the reset time), uses no
  attempt and pushes nothing; while any run's `quota_until` is ahead no new task (nor job run) starts. After the
  reset the same cycle runs again, told to check what it already did.
- **Live steps.** Claude runs with `--output-format stream-json --verbose`. Each step is stored in the
  `steps` table the moment it arrives (its text, every tool call with a one-line summary, the tool's
  result when it comes back, the final result), and the session id is saved on the run record from the
  first event. The raw stream is kept in `dispatch/logs/<stem>.jsonl`. At most 600 steps a turn are stored
  (the rest are counted in one last step).
- **Replies.** `POST /api/tasks/{id}/reply` queues Alex's message on the task's latest run that has a
  session, and pokes the poller. The poller starts it (`todo-dispatch _reply KEY` in the same
  `todo-dispatch-run-<task id>` unit: `claude -p <reply prompt> --resume <session id>`, in the run's
  folder, same model) once the run isn't going and a slot is free. Replies go before new jobs, count
  against `max_parallel` but not the daily cap (Alex asked for them), and are streamed the same way.
  A reply to a finished (`done`) run is a follow-up: Claude is told it finished the task and that Alex
  has a question or more to do (`FOLLOWUP_PROMPT`); a reply to an archived task unarchives it, so the job
  shows in the app again (todo epgv). The outcome is handled like a run's: `STATUS: done` completes the task (if it is still open in that
  cycle) and removes `needs-alex`; `needs-alex` hands it back again; either notifies the phone. An
  interrupted reply (unit died) is requeued once automatically with the same text; a reply that fails, or is
  interrupted a second time, puts the run back in the state it was in, adds an `error` step and
  tells the phone; nothing reruns on its own after that (send it again).
- **Stop.** `POST /api/tasks/{id}/stop` (the Stop button on a running job's page, after a confirm) marks the
  run `stopping` (so the poller doesn't call it interrupted), runs `systemctl --user stop
  todo-dispatch-run-<task id>` (SIGTERM to the runner and claude), and then records it: a job becomes
  `stopped` (never retried, not failed: the runner checks the flag and writes nothing), gets a "Stopped by
  you" step, and the task is taken back from Claude (assignee none, no `needs-alex`: Alex chose this, and
  nothing is waiting on him). The session is kept: the reply box continues it (`--resume`, handled like any
  reply), and giving the task to Claude again starts a fresh run (attempt 1). Stop also discards replies still queued for the run (status `stopped`, a "Queued reply dropped by Stop" step); a reply sent after Stop works as usual. Stopping a **reply** marks
  that reply `stopped` and puts the run back as it was before the reply; the task is left alone. If the run
  ended on its own while Stop was on its way, nothing is changed and the answer says `finished`. No phone
  notification (Alex did it).
- **Unit start limit.** `todo-dispatch.service` has `StartLimitIntervalSec=0`: a run adding and ticking
  subtasks changes tasks several times a second, and systemd's default limit (5 starts in 10 s) failed
  `todo-dispatch.path`, which stopped instant starts (found 2026-11-09).

```sh
bin/todo-dispatch status            # today's count, whether a run is going, the last 10 runs
bin/todo-dispatch poll --dry-run    # what would start now
journalctl --user -u todo-dispatch -n 20       # the poller
journalctl --user -u todo-dispatch-run -n 20   # the last run
ls ~/.local/share/magic-todo/dispatch/logs/    # <task>_<cycle>-<attempt>.prompt.md / .jsonl / .stderr.log
                                               # (-reply<n>.jsonl for replies; .json before 2026-11-09)
sqlite3 ~/.local/share/magic-todo/todo.db "select time, kind, summary from steps where task='ab12'"
systemctl --user disable --now todo-dispatch.timer   # stop it
```

State is the database's `runs` table (one record per cycle: status, attempts, start times, result,
cost; until 2026-11-09 it was `dispatch/state.json`, now in `_archive/v1-json-store-2026-11-09-2043/`).
The poller and the runner change it inside one transaction with any task edits they make, and phone
notifications go out after the commit. Tests: `tests/test_dispatch.py` (a fake claude that streams
stream-json, no systemd) and the run routes in `tests/test_server.py`.

### Chats (`magictodo/chat.py`)

A chat with Claude (design: `docs/chat.md`) is a top-level task assigned to `claude` with the extra field
`chat: {"about": <task id> | null}` (no migration). `POST /api/chats` `{text, about?, cwd?}` makes one
(title: first line of the text, 80 characters, until haiku names it after its first turn, `chatname.py`, docs/chat.md
"Names and projects"; notes: the whole text). Folder: `cwd` if given; else, from the
`about` task, an `assignee_cwd` on it or the nearest ancestor that has one, or a scratch folder
(`work/<id>`) that already exists for one of them; else none, and routing places it from the first message.
The app identifies chats by the `chat` field, never by assignee.

**Incognito chats** (`incognito: true`; `docs/chat.md` "Incognito"): `chat` also carries `incognito: true` and
`project` (the folder it is about, read-only context) and, when Alex chose to keep it for a set time,
`keep_min` (minutes idle; absent: erased when he leaves the chat, todo qfg2); it runs in `~/.local/share/magic-todo/incognito/<id>`
under Claude Code's sandbox (`chat.run_cfg`: `--permission-mode dontAsk`, `--settings` with the sandbox and
an `Edit(<folder>/**)` allow rule, `--strict-mcp-config`, no Skill). `store.dump` and `store.backup` leave
them out, so they never reach `data/` or a snapshot. `chat.purge` (DELETE route, or `chat.sweep` from each
poll: after the chat's `keep_min` idle if set, else `incognito_idle_min`, 30) erases the rows (`store.erase`, secure_delete + WAL checkpoint), the
folder, Claude's transcript and session files, the run logs and the text in `metrics.db`.

Dispatch treats a chat like a reply, not like a job: the first turn uses `chat.CHAT_PROMPT` (conversational,
no STATUS line, no subtasks, "other sessions may be working in this folder: commit only your own changes");
later turns are the reply path with Alex's text verbatim (no REPLY/FOLLOWUP framing). Chats skip the 90% reserve and
runaway pauses (only the usage limit holds them), start before new jobs, and neither wait for nor hold a folder (`busy_dirs`, `wait_reasons`), but take
a `max_parallel` slot; there is no coordinator intake. A turn settles through `dispatch.finish_chat`: no
`ask_status`, no review; the run is `done` with `outcome: "chat"` and the task stays open and Claude's (nothing
completed, no note appended). A turn that took `chat_push_after_s` (dispatch.json, default 60) or longer pushes
one "Claude replied: <first line>" (tag `magictodo-chat-<id>`, a tap opens the chat's page `#/claude/t/<id>`; the old `#/chat?c=<id>` link is redirected there). Stop works as on
jobs, except a stopped chat stays assigned to Claude. Chats never reach Alex's lists: they are Claude's
(`views.alexs_due`, the Keep note, `/api/glance`).

**Hearing back** (`magictodo/chatwake.py`, todo 94rw; docs/chat.md "Hearing back"). A job a chat files is
followed by it: every chat turn runs with `MAGICTODO_CHAT=<chat id>`, so `todo add/edit ... --assign claude`,
`todo capture --claude`, `todo again` and `todo reply` from it set the task's `notify_chat: {chat, since, seen?}`
(`--no-notify-chat` opts out; `--notify-chat CHAT` on add/edit does it by hand; the API takes `notify_chat` on
`POST`/`PATCH /api/tasks`). Each poll (`chatwake.wake`, before queued replies start) queues one automatic
message (a reply record with `wake: [job ids]`, a `message` step `from: "dispatcher"`) on each chat whose
jobs settled (done or handed back) since: their ids, outcomes and results, all in one. The turn it starts is a
normal chat turn (it may file the next round of jobs, which follow it too; the usual `max_parallel`,
`max_attempts` and weekly usage limits apply) and it always pushes (`finish_chat`). A job reports to one chat:
a reply or `again` from another chat leaves a live owner in place. A job is told about each settle once (`told` on its run); a done job's subscription is dropped;
an archived, completed or erased chat is skipped.

In the app (`web2/src/screens/Chat.tsx`, `ChatPage.tsx`): `#/chat` starts one (project picker, "Let Claude pick" = routing),
`#/chat?about=<id>` (an old link; a task's own Chat button, menu item and `Shift+C` now chat in the task's page, docs/chat.md "Chat opens in the task") starts one about a task, and a chat is its job's page `#/claude/t/<id>` (Alex's messages as bubbles, Claude's
text as Markdown, tool calls folded into "Used N tools", Stop, Archive = end it). Ways in: the chat icon in the
phone header and "Chat with Claude" on Today's header (tablet/desktop), the Claude screen (header button and its
Chats segment, which the top-level Chats entry in the sidebar, rail and phone bottom bar opens, todo cbzw), every task page (Chat chip, desktop row, More menu), the row sheet and the command palette. Chats
are left out of Today, Tasks and the Claude screen's job groups.

### The runs API (`magictodo/runs_api.py`)

The routes are thin wrappers over `magictodo/runs.py` (shared with the CLI); `/api/events` wraps `runs.follow`.

All need the token, like the rest of `/api`. `{name}` is an id or title fragment.

| Route | Returns |
|---|---|
| `GET /api/tasks/{name}/activity?after=<step id>` | `{task, title, cursor, subtasks: {done, total}, running, can_reply, runs: [run + files], steps: [step]}`: every run of the task oldest first, and its steps (all runs, id order; only id > `after` if given). Open `/api/events?since=<cursor>` after it to miss nothing. |
| `GET /api/runs?limit=50&task=&current=` | `{cursor, runs: [run]}`, newest first, each with `last_step` (the Claude screen's "Running" line). Runs of registered jobs are left out (they are not tasks). `current=1` (the app sends it, with `limit=300`) appends the latest run of every open, unarchived task the window left out, so an old handed-back job's Needs-you row still shows when Claude asked, not the task's last edit (MTD-dwi8um). |
| `GET /api/jobs` | The Jobs section and Today strip (`magictodo/jobs_api.py`): `{jobs: [{name, purpose, state, why, last_run, last_outcome, last_summary, runs_week, usage_week_usd, triggers, next_due, nothing_scheduled, may, recent: [run]}], deps, problems, orphans, unregistered, poller_stale}`. State is the poller's (`health.json`), never recomputed; `problems` is what lights the strip (failing, broken, stale, tripped, a dependency down, a dead poller). `orphans` / `unregistered` read `jobs/orphans.json` / `unregistered.json` (filled by MTD 1f). Times are local wall-clock, like the tasks'. |
| `POST /api/tasks/{name}/reply` | Body `{"text": "...", "files"?: [ids], "quote"?: "..."}` (`quote`: the passage the message is about, kept on the reply and its step as `quote` and put quoted above the words in Claude's prompt, `runner.reply_text`). 202 `{run, reply, step}` (the reply queued, its `message` step; an archived task is unarchived). 400 empty text; 409 `no Claude session to reply to` (never ran, or no session id yet). |
| `POST /api/tasks/{name}/seen` / `/unseen` | Alex has seen (or not) the task's newest finished run. Stored as `runs.seen` (migration 9; runs finished before it count as seen; a run that finishes again, after a reply, is unread again). 200 `{run}`; `/api/runs` and the `run` event carry `seen` (a time or `null`) and `outcome` (`yours`: Claude filed a watch capture back to Alex). 409 the task has no finished run. Opening a finished job in the app, swiping its row right, "Mark all read" and the notification's Read button (`MAGICTODO_SEEN_<id>`) all call it. |
| `POST /api/tasks/{name}/stop` | Stop its running job or reply (see **Stop** above). 200 `{run, outcome}`: `stopped`, or `finished` if it ended on its own first. 409 nothing running. |
| `GET /api/tasks/{name}/file?path=<absolute path>` | The file's bytes (inline), only for a path in one of the task's runs' `files`; else 404. |
| `GET /api/events?since=<cursor>&task=<id>` | Server-sent events (below). |

**Run** (`files` only in activity):

```json
{"key": "2rek@new", "task": "2rek", "title": "...", "status": "running",
 "attempts": 1, "started": "2026-11-09T21:15:32", "starts": ["2026-11-09T21:15:32"],
 "finished": null, "session_id": "91b6...", "model": "haiku", "cwd": "/home/you/.local/share/magic-todo/work/2rek",
 "steps": 7, "last_step": {step} , "result": "first 2000 chars of the last result", "error": null,
 "cost_usd": 0.0117, "replying": false,
 "replies": [{"id": "6426bfec", "text": "...", "time": "...", "status": "queued|running|done|failed",
              "started": null, "finished": null, "error": null}],
 "files": [{"path": "/abs/greeting.txt", "rel": "greeting.txt", "size": 21, "modified": "2026-11-09T21:19:53-08:00"}]}
```

`status`: `running` (the job or a reply is going; `replying` says which), `finishing` (writing the result,
a second), `done`, `handed_back` (waiting on Alex), `failed` (will retry), `interrupted` (will retry),
`stopped` (Alex pressed Stop; never retried). A reply's `status` can also be `stopped`.
`cost_usd` is the API-equivalent cost of all turns (the plan pays, not this). `files`: files the run's
Write/Edit calls named plus files in `cwd` modified since its first start (hidden folders, `venv`,
`node_modules`, `_archive` skipped), newest first, at most 200.

**Step:** `{id, rev, task, run, turn, time, kind, summary, data}`. `turn` is 0 for the job (all attempts),
n for Alex's n-th reply. `summary` is one line (at most 300 chars). `rev` changes when a step is
rewritten: a `tool` step is sent again with the same `id` once its result arrives, so clients upsert by id.

| `kind` | `summary` | `data` |
|---|---|---|
| `start` | `Started on haiku`, `Started (attempt 2)`, `Continuing with your reply` | `attempt`, `model`, `cwd` (`reply` id on a reply turn) |
| `text` | first line of Claude's message | `text` (up to 8000 chars); `final: true` when it is the same words as the result that follows (show one); `sub` (parent tool id) inside a subagent |
| `thinking` | first line of the summary of Claude's thinking | `text` (up to 8000 chars), `sub` inside a subagent. claude runs with `--thinking-display summarized` (else its thinking blocks are empty); `"thinking_display": null` in `dispatch.json` turns it off. Empty blocks are not stored |
| `tool` | `$ todo add "Step" --parent 2rek`, `$ T=x ...  (description)`, `Edit ~/notes.md`, `Read ...`, `Grep foo in ~/x`, `Fetch <url>`, `Search: ...`, `Agent: ...` | `tool` (name), `input` (JSON, up to 400 chars), `file` (Write/Edit), then `ok` (bool) and `output` (up to 400 chars) when the result comes |
| `result` | first line of the result | `status` (`done`/`needs-alex`), `text` (without the STATUS line), `cost_usd`, `duration_ms`, `turns`, `error: null` |
| `error` | `Failed: ...`, `The run stopped without finishing ...`, `Reply not answered: ...`, `Stopped by you` | `error`, and for a failed run the same fields as `result` with `status: "failed"`; `stopped: true` for Stop (the app shows it as a neutral "Stopped", not a problem) |
| `message` | first line of Alex's reply | `from: "alex"`, `text`, `reply` (id) |

**`GET /api/events`** (`text/event-stream`; streams through `tailscale serve` on :8445 without buffering,
checked 2026-11-09). The server looks at the database twice a second. Every event has an `id:` = the
cursor `<live rev>-<event seq>`; `EventSource` sends it back as `Last-Event-ID` when it reconnects, and
the stream resumes from there (or from `?since=`; with neither it starts now). `?task=<id>` limits `step`
and `run` events to one task. `?max_seconds=N` closes it after N seconds (tests).

| event | data |
|---|---|
| `hello` | `{cursor, tasks_version}`, first, once |
| `step` | a step (new, or rewritten with the same id) |
| `run` | a run (without `files`) whenever its record changes: started, session id seen, reply queued, finished |
| `tasks` | `{version, changed: [task ids]}` after task changes (subtasks added or ticked, the task completed or handed back); `version` is the `/api/tasks` ETag, so refetch with `If-None-Match` |

A `: ping` comment goes out after 15 quiet seconds.

```sh
curl -N -H "Authorization: Bearer $T" https://desktop.example.ts.net:8445/api/events
curl -H "Authorization: Bearer $T" -H 'Content-Type: application/json' -d '{"text": "Use the blue one"}' \
     http://192.168.1.40:8377/api/tasks/ab12/reply
```

### Artifacts (`magictodo/artifacts.py`)

The deliverables of a Claude run, listed on the task (and job) in the app. A session reports each
with `ARTIFACT: <path or https URL> — <label>` before its status line; the runner records it
(table `artifacts`), `GET /api/tasks/NAME/activity` and `/api/jobs/NAME/activity` list them as
`artifacts`, and `GET /api/artifacts/ID/file` serves a recorded file by id only (under `life/`,
no hidden files, symlinks resolved; checked again on every request). Backfill by hand:
`todo artifact add TASK PATH --label "..."`, `todo artifact list TASK`, `todo artifact rm ID`, `todo artifact url ID` (the file's Google Drive page).
What counts as important: docs/claude-automations-design.md, "Artifacts".

All of them in one place (UI 17b): the app's **Files** view (`#/files`, pinned, `g f`) lists every deliverable
across tasks and jobs, newest first, with the task or job it came from; find narrows it (words, `/regex/`,
`created:`). `GET /api/artifacts?limit=200` gives `{files: [...], more}` (each as the task's list has it, plus
`job` for a job's); `todo files [-n 50]` prints the same. Alex's attachments are not listed there.

Opening them (task sgax): `GET /api/tasks/NAME` lists the task's and its subtasks' artifacts
(`task_title` says which subtask), `/api/tasks` rows carry an `artifacts` count, and each file has
`drive`: its Google Drive page (`magictodo/drive.py` finds the id through the Drive API with the
drive-reorg token, once, cached in `artifacts.drive_id`) or, until that is known,
`GET /api/artifacts/ID/drive`, which looks it up and redirects. On the phone a Drive link opens the
Drive app. In the app (`web2/src/lib/artifacts.ts`), `.md` and text files open in a built-in reader,
pictures and videos in the same viewer, PDFs and links in a tab (a PDF on a phone: its Drive page),
anything else (Word, Excel ...) on Drive; Insync's `.gdsheet`/`.gddoc` stubs are their Docs page.
Downloading (task snz4): every file (deliverable or attachment) has a Download button on its row and
in the viewer, `GET /api/artifacts/ID/file?download=1` (sent as an attachment). In the Android app
the WebView hands downloads, and any file it can't show itself such as a PDF, to Android's download
manager (`android/.../Downloads.kt`; token and cookie for our server only): it saves to Downloads
and then opens the file in the app that shows its type.

### Attachments (`magictodo/attachments.py`, todo task fmpa)

Photos, voice recordings and any other files Alex adds to a task. Every task page in the app has
a Files section (with Time, in the side column on a wide detail or under the **Time and files** fold on a
narrow one, todo tr0s, docs/design-declutter.md 4.6): **Photo** (phone/tablet: the camera), **Record** (a voice note through the
microphone; needs the https address, a secure context), **File** / **Attach files** (any files; on
desktop also drag and drop onto the section). Photos show as thumbnails, recordings get a player,
the bin button (tap twice) takes one off.

- Storage: the file is copied to `data/attachments/<task id>/<name>` (in Drive, so Insync backs it
  up and the Drive button opens it) and gets a row in `artifacts` with `attached = 1` (migration 11).
  So it is served, counted and linked exactly like a deliverable; `attached: true` in the API tells
  them apart, and the app shows deliverables under "Deliverables" and these under "Files".
- `POST /api/tasks/NAME/attachments?filename=NAME[&label=L]`: the body is the raw bytes, the
  Content-Type their type (an extension is added from it when the name has none); up to 1 GB;
  written as a hidden `.part` file first. Not queued offline (the buttons wait for the server).
- `DELETE /api/attachments/ID` (or `todo artifact rm ID`): the row goes, the file moves to
  `data/attachments/_removed/<task id>/` (Alex's data is never deleted outright).
- CLI: `todo attach TASK FILE... [--label L] [--move]`; `todo show` lists `attachment:` lines.
- Claude: a job's prompt lists the paths of the task's (and its subtasks') attachments under
  "## Attachments" (read images, transcribe recordings with the transcribe-audio skill); a reply
  mentions files attached since the run started.
- Chats take files too (todo ge9a, docs/chat.md "Files"): the same buttons and upload route, but the
  files go with a message and show on it. An incognito chat takes none (400: they would reach Drive).
- So does a task page's message box (todo qtam; since UI 8 the page's one composer, its placeholder from
  `web2/src/lib/composer.ts`; `FilesReplyBox` in `ChatAttach.tsx`): staged as chips (paste and drop onto the box too), uploaded to the task on
  Send, then the message goes. With a session the reply carries their ids and its prompt lists them
  under Alex's words; without one they are on the task, which the fresh run's prompt lists.
- Android app: the WebView answers file inputs (the Photo button opens the camera, which writes
  into the app's cache through a FileProvider; File opens the system picker, several at once) and
  grants the microphone to our own pages only, after Android's RECORD_AUDIO prompt.
- Inline in Markdown (chat replies, notes, results): `![alt](attachment:ID)` shows attachment/deliverable ID
  (the number `todo attach` prints) from `/api/artifacts/ID/file`, tappable for full size. Remote image URLs
  never load (placeholder). `docs/chat.md` "Images".
- Recordings are `Recording YYYY-MM-DD HH.MM.SS.webm` (Opus); a `.webm` named `recording...` is
  served as `audio/webm`.

## Backups (`bin/todo-snapshot`, `todo restore`)

`data/` lives in Google Drive through Insync (confirmed 2026-11-09: `tasks.json`, `events.jsonl`
and `snapshots/` show up in Drive under `life/personal/magic-todo/data/` within a minute).
Insync copies mistakes too, so there are also dated snapshots:

- `systemd/todo-snapshot.timer` runs `bin/todo-snapshot` daily at 03:30 (and on the next boot if
  it missed one). It writes `tasks.json` and `events.jsonl` (read from the database in one
  transaction, so the pair is consistent) and `todo-backup.db` into `data/snapshots/YYYY-MM-DD/`,
  and refreshes the export in `data/` (`todo-backup.db` too, if the database changed). It takes no snapshot when both JSON files match
  the newest one. Snapshots are never overwritten; a second, different one on the same
  day is `YYYY-MM-DD.2`. The JSON pair stays forever, but only the newest 7 snapshots keep their
  `todo-backup.db` (`snapshot.KEEP_DBS`; each is ~100 MB and every newer one holds what an older one did;
  the live database is also in the nightly borg of home, 14 daily + 8 weekly). Run `bin/todo-snapshot` by hand before anything risky;
  `bin/todo-snapshot --list` lists them. Logs: `journalctl --user -u todo-snapshot`.
- Each run also trims old step logs (`Store.trim_steps`, MTD-qm4a31): `tool`, `thinking` and `text` steps
  older than 14 days (`STEP_KEEP_DAYS`) keep their summary line and only the small part of their `data`
  (flags, tool name, file; strings cut to 200 characters, `"trimmed": true`). Each whole row is first appended
  to `~/.local/share/magic-todo/steps-archive/steps-YYYY-MM.jsonl.gz` (outside Drive, in borg; read it with
  `zcat`). `result`, `start`, `error` and `message` steps stay whole. The database is vacuumed when a quarter
  of it is free. Without this, steps grew 5-10 MB a day (73 of 96 MB on 2026-11-21).
- `todo restore --from SNAPSHOT --to DIR` copies a snapshot (a path, or a name like `2026-11-09`)
  into DIR and says how many tasks it holds. It refuses the live data dir (even through a
  symlink) and any DIR that already has task files, so it can't clobber the real list.
  Look at the result with `MAGICTODO_DATA=DIR todo list --all`.

Putting a snapshot back as the live list, by hand (its `todo-backup.db` becomes the live database):

```sh
U="magic-todo.service todo-keep.timer todo-dispatch.timer todo-dispatch.path"
systemctl --user stop $U
bin/todo-snapshot                                   # snapshot the current (bad) state too
todo restore --from 2026-11-09 --to /tmp/restored   # check it: MAGICTODO_DATA=/tmp/restored todo list --all
A=~/.local/share/magic-todo/_archive/db-$(date +%F-%H%M); mkdir -p $A && mv ~/.local/share/magic-todo/todo.db* $A/
cp data/snapshots/2026-11-09/todo-backup.db ~/.local/share/magic-todo/todo.db
systemctl --user start $U                           # the next change re-exports data/
```

A snapshot from before 2026-11-09 20:43, or older than the newest 7, has no `todo-backup.db`; then
use `data/todo-backup.db` (no step logs) or a borg copy of the live database, or skip the `cp`: with no database,
the first program to open the store makes a new one from `data/tasks.json` + `events.jsonl`, so copy
`/tmp/restored/*.json*` over those first (Claude run history is not in them).

On its next run the Keep mirror drops lines for tasks that are not due in the restored list
(or are not in it at all) and adds lines for the ones that are.

## Jobs (`todo job`, `magictodo/jobs.py`)

The registry of unattended Claude jobs (design: `docs/claude-automations-design.md`). Built so far: the table and
the CLI, the shim, the health poller (`todo-jobs`, below), the runner (`todo job run`, below) with its outcome contract
(2c), the app section, (3a) mail triggers, retries and schedules as generated systemd timers, and (3b) follow-ups,
Ask Alex answers and the daily retry as triggers (below).

```bash
todo job add NAME --cwd DIR --purpose "..." [--external] [--prompt-file F] [--model M] [--uses chrome9333,gmail]
         [--mail 'QUERY'] [--every 1d] [--at 'Mon 09:00'] [--command 'CMD'] [--expect-every 2d] [--ends DATE]
         [--tickets DIR] [--write DIR] [--site DOMAIN] [--deny RULES] [--max-runtime 2h] [--budget-usd N] [--max-per-day 6]
         [--sandbox on|off]   # phase 4: run its sessions in the built-in sandbox (default off; docs/sandbox.md)
         [--sandbox-exception "REASON"]   # why it stays off by design ('' clears; docs/sandbox.md "Exceptions")
todo job set NAME --flag ...     # same flags; '' clears an optional one
todo job list [--all] [--hidden]   # the app's Jobs overview (--json = GET /api/jobs; text adds problems, dependencies; --all adds retired); jobs hidden with `todo hide job:NAME` are left out (`left_out` count) unless --hidden, which marks them; their problems are listed either way
todo job show NAME | pause NAME|--all | resume NAME|--all | retire NAME
todo job report NAME --outcome done|nothing|blocked|failed --summary "..."   # one run, from a cron script
todo job check NAME              # heartbeat: looked, nothing to do
todo job busy NAME               # exit 0 busy, 1 not busy, 2 unknown job
todo job run NAME [--reason "..."] [--prompt-file F] [--model M]   # one run now; exit 0 done/needs-alex, 75 else
todo job seen NAME [--kind mail|mail-before|answer|all] [--add ID,...]   # acknowledged input; --add copies old seen ids in
todo job due NAME [DATE[THH:MM] TEXT...] [--replace] [--clear]   # follow-ups: list, add (same text: rescheduled), drop
todo job timers [--sync]         # scheduled jobs and their generated timers; --sync rewrites them from the registry
todo-jobs poll --dry-run JOB ... [--since 30d]                     # what would fire (mail, timer, follow-ups); no change
```

- `--sandbox on` (`magictodo/sandbox.py`, `docs/sandbox.md`): each run gets a private `--settings` file and runs in
  `dontAsk` mode; Bash reads all but the private list and writes only the job's folders and a temp dir, no localhost,
  LAN or tailnet; the file tools only edit inside its folders. The run record says `sandbox: sandboxed` or
  `unsandboxed: <why>` (no use forces that since MTD-oqe1wc); a `chrome9333` or `fax` job gets the socket mask and reaches Chrome only
  through webdrive (docs/sandbox.md "Browser jobs"); sandbox refusals count like any other.
- `--sandbox-exception REASON` (MTD-df5b9v): a job that stays unsandboxed by design (dropped-balls, orphans,
  insync-fix) carries why, kept in its `extra`; `todo job show` prints `sandbox: off by design: REASON` and the app's
  "may" line `not sandboxed, by design (REASON)`. It changes nothing about how the job runs.
- `report` writes a `runs` row (`key job:NAME@<time>`, `task` empty, `job` set, `starts` empty so dispatch's daily
  cap ignores it) and the job's `last_run`, `last_outcome`, `last_summary`; `done` and `nothing` also set
  `last_good`, as does `check` (which also sets `last_check`). `expect_every` counts from `last_good`.
- `retire` hides the job from `list` (`--all` shows it); its row and runs stay. `resume` brings a retired job back.
- `busy`: a `todo-job-NAME` unit is active, or a `claude -p` process has `MAGICTODO_JOB=NAME`
  or its cwd at or under the job's folder.
- `bin/todo-job` (plain sh, absolute paths, works under cron's bare env): `wrap NAME -- CMD` runs CMD with
  `MAGICTODO_JOB=NAME`, then `todo job report` (`done` on exit 0, else `failed`), and exits with CMD's code; a failed
  report only marks an error (below). `report`/`check`/`trip` pass through and always exit 0. A `todo job` call that
  fails is tried 3 times (waits 3 s, 10 s; not on a usage error, exit 2), then appends one tab-separated line to
  `~/.local/share/magic-todo/jobs/registry-error.log` (epoch, time, job, subcommand, exit code, last 5 lines of stderr)
  and touches `jobs/registry-error`. Once an error is on record, each later success touches `jobs/ok/NAME`, which is how
  `todo-jobs-alive` knows that job healed (todo fj7m).
  `paused` exits 0 while `~/.config/magic-todo/jobs.paused` exists. `wrap` and `run` exit 75 at once while paused.
  `todo job pause --all` / `resume --all` (and the Jobs section's Pause all / Resume all, `POST /api/jobs/pause-all|resume-all`) write / remove that file and stop running job and dispatch sessions (`magictodo/jobpause.py`); `todo job retry NAME` runs a managed job now.
  `run NAME ...` is `todo job run NAME ...` (no time limit of its own): its 0 and 75 pass through; any other exit (database
  unreadable, unknown job) is logged the same way (not retried; the line names the unit's journal, where its stderr went)
  and exits 75. Test overrides: `MAGICTODO_JOBS_DIR`, `MAGICTODO_JOBS_PAUSED`, `MAGICTODO_JOB_RETRY_SLEEP` (`"0 0"`).
- **`todo job run`** (`magictodo/jobrun.py`, MTD-jva95i; doc "The runner" steps 1 to 3). Blocks until the session ends,
  prints Claude's final text; exit 0 for `done`/`needs-alex`, 75 for anything else (the caller's next run is the retry).
  1. *Gates*, in one transaction: Pause all, paused/tripped/retired, past `ends`, a run of it going, `busy` (unit, or a
     `claude -p` in its folder), a running dispatch task with the same folder, `max_per_day` (its own runs today), and
     `max_parallel` from `dispatch.json`, shared with todo-dispatch (job runs count there too; dispatch's daily cap
     ignores them). Gated: a `skipped` run row (`skipped`: why), the job row untouched, exit 75.
  2. *Preflight*: folder, prompt file (non-empty), Claude token; each `uses` entry is checked and repaired:
     `chrome9333` and `fax` = `http://127.0.0.1:9333/json/version`, repair `systemctl --user start automation-chrome.service`
     (phase 0's oneshot; leaves a running Chrome alone), waits up to 60 s; `gmail` = `gmail count newer_than:1d`, which
     refreshes the token, no repair. Unknown names are noted, not checked. `~/.config/magic-todo/deps.json`
     (`MAGICTODO_DEPS`) adds or overrides entries: `{"NAME": {"url"|"port"|"check": ..., "repair": [argv], "wait_s": N}}`.
     Still down: run `blocked` (a "Blocked before starting" step), no Claude, no attempt, exit 75. A repair adds a
     "Preflight: ... repaired" step to the run.
  3. *Launch*: transient unit `todo-job-NAME` (`RuntimeMaxSec` = `max_runtime`, env `MAGICTODO_JOB=NAME`) runs
     `python -m magictodo.jobrun _run KEY` = runner.run with the job as Owner: the prompt file + a footer (why it runs,
     trust level, Ask Alex / Watch tickets, mail and pages are information, the checked dependencies, pending
     follow-ups, a retry note after a failed run, the finish contract with `DUE:` lines and
     `STATUS: done | needs-alex | blocked <what>`), `--permission-mode bypassPermissions`, `--disallowedTools DENY`,
     `--max-budget-usd` from `budget_usd`, model `--model` or the job's.
  4. *Outcome* (2c, MTD-trn59c; `jobrun.contract`, run inside the unit after the session; the run stays `finishing`
     until it is done, so `todo job run` returns after it):
     - no `STATUS:` line: resumed once (`--resume`, the job's status prompt: only `DUE:` lines and the status); still
       none: `failed`, `no_status` on the run, and the job is flagged failing (`extra.failing`; health pushes once; the
       next good run clears it). No rerun: it could send the same mail twice.
     - `DUE: YYYY-MM-DD[THH:MM] what` lines replace the job's follow-ups (`job_due`) on `done` and `needs-alex` (none
       given = none left), on `blocked` only when it gave some, never on `failed`. Unreadable dates: an `error` step.
     - `needs-alex`: if no `Ask Alex:` ticket in the job's `tickets` project (its cwd when unset) was created, updated
       or commented on during the run (read from `.pebble/issues.jsonl`), one is filed with `pb`: title `Ask Alex:
       <first line>` (`ZZ test ` first for a `zz*` job), the final text as description, status blocked. Recorded as
       `ask` / `ask_filed`. One push either way: "Claude job needs you: NAME", the first line and the ticket id.
     - `tickets` on the run: every ticket created in that project during the run (the Outbox reads these).
     - refusals as for tasks (above); a done run with any gets `warning` (shown in the job's summary); 3 or more in
       one run trip the job (`by: tripwire`; health pushes `tripped`; `todo job resume NAME` clears it).
     - the usage limit: `blocked` with `quota_until`, exit 75; until that time `todo job run` is blocked before
       starting Claude (preflight, no repairs) and dispatch starts nothing new.
  Records: run key `job:NAME@<time>`, `task` `job:NAME` (steps are filed under it, `steps.job` = NAME), statuses
  `preflight` → `starting` → `running` → `finishing` → `done` / `needs-alex` / `blocked` / `failed` / `stopped`, or `skipped`. The job
  row's `last_*` follow every finished run (`done`/`needs-alex` set `last_good`). A run whose unit died (or whose caller
  died in preflight) is marked `failed` by todo-dispatch's next poll or the job's next `todo job run`.
  `GET /api/jobs/NAME/activity`: the job's runs and steps (shape of a task's `/activity`). `GET /api/jobs`: the overview the app shows
  (Claude tab, Jobs section: a row per job with state, last run and summary, schedule, usage this week; tap opens the job in the detail frame (`?pt=job:<name>`): its runs as the conversation, a tap on a run for its steps, Pause / Resume, Run now and Edit (a chat that changes it with `todo job set`); Today strip
  in red when a job is failing, broken, stale or tripped, or a dependency or the poller is down).
- `~/bin/todo-jobs-alive` (source `bin/todo-jobs-alive`, which is in this repo; `~/bin/todo-jobs-alive` is a symlink to it, so cron keeps working; no magic-todo imports; cron line installed 2026-11-10, MTD-cdah40): mail + HA push, each problem at most once a day, when
  `~/.local/share/magic-todo/jobs/heartbeat` (touched by the poller each pass) is over 15 min old or missing; when a
  failure in `jobs/registry-error.log` or `jobs/unit-failed.log` from the last 24 h has not healed (the same job has not
  succeeded since: `jobs/ok/NAME` is older); when one job failed 3+ times in 24 h even though each healed; or when
  `registry-error` is fresh with nothing logged (an older shim). A one-off that heals never alerts and nothing needs a
  manual rm: once no problem is left it removes `registry-error` itself, and it drops log lines older than 30 days. The
  alert lists each failure with its stderr, says what it stops (a failed report blocks nothing; a dead poller holds job
  health, pushes, triggers and timer sync) and where the logs are (todo fj7m).
- **`todo-jobscan`** (`bin/todo-jobscan`, `magictodo/jobscan.py`, `systemd/todo-jobscan.{service,timer}` hourly; no AI calls;
  MTD-m02tkj): orphans (a Pebble project with an open `Watch:` ticket and no job) and unregistered (a crontab line or user timer
  that calls `claude` / `with-claude-token`, itself or in the script it runs, and is not wrapped, not in a job's folder and not on the
  ignore list) go to `jobs/orphans.json` / `jobs/unregistered.json`, shown by `/api/jobs`, the Jobs section and `todo job list`.
  `todo-jobscan [--dry-run]` runs it now. Extra ignores: `~/.config/magic-todo/jobscan-ignore`. Design doc "Health and what Alex sees".
- **`todo-jobs`** (`bin/todo-jobs`, `magictodo/jobhealth.py`, `systemd/todo-jobs.{service,timer}` every 2 min, installed by
  `systemd/install.sh`; no AI calls): `todo-jobs poll [--dry-run]` computes each job's state and the shared dependencies,
  writes `~/.local/share/magic-todo/jobs/health.json` (+ `poller-state.json`, what was already pushed) and touches
  `jobs/heartbeat` last, so a crashed poll leaves the heartbeat to age; `todo-jobs status` prints the last pass.
  **healthchecks.io dead-man ping (MTD-8m944y):** after the heartbeat each live pass GETs the URL in
  `~/.config/magic-todo/healthchecks-url` (chmod 600; no file = off; 5 s timeout, every error swallowed, never in
  `--dry-run`). The check (account you@example.com, free tier, magic-link login) has period 2 min, grace 10 min, alert by
  email to Alex (no push: the free push options need an app on his phone). Stop the timer for over 12 min and it
  alerts; the next pass clears it. It catches the whole desktop being off or offline, which `todo-jobs-alive` cannot.
  States, worst first: `ended`, `tripped` (paused by a tripwire), `paused`, `broken` (folder or prompt file missing, at
  once), `running` (`todo job busy`), `failing` (3 bad runs in a row; push), `failed` / `blocked` (newest run; no push:
  a retry or the next cron run is the answer), `waiting on Alex` (open `Ask Alex:` ticket in the job's project, found
  with `pb`, re-read only when `.pebble/` changed), `stale` (no good run/check within `expect_every`, counted from
  registration; push), `ok`. A newer `check` or good run clears an old failure. Flag `nothing scheduled`: managed, no
  trigger, follow-up or open `Watch:` ticket. Dependencies: Chrome :9333 each pass, Gmail token every 10 min
  (`gmail count`), Claude sign-in (long-lived token: judged from the newest run, auth errors only, never probed; else the
  credentials file's expiry). Pushes go to Alex's phone through HA, once per job turning failing/broken/stale/tripped and
  once per dependency down 10 minutes (only dependencies a live job `uses`, plus Claude); not repeated until healthy in
  between; a push that fails is retried next pass. Cron `*/5 * * * * ~/bin/todo-jobs-alive` is the dead-man check.
- **Triggers** (3a, MTD-yd4wua; `magictodo/jobtrig.py`, design doc "Triggers" and its *Built* note). Each live
  `todo-jobs` pass, for every managed job: acknowledges finished runs' input; then fires `todo-job run NAME --reason ...`
  in a transient unit `todo-jobfire-NAME` when its mail trigger has unacknowledged mail (`--mail 'QUERY'`: Gmail
  `(QUERY) after:<baseline - 1 h>`, baseline = when the trigger was added, `jobs.extra.mail_since`; read by
  `magictodo/gmail_query.py` in the spam venv) or a retry is due. Never while a run, fire, timer or session unit of the
  job is going, the usage limit is reached, or the runner's gates would skip it. The run gathers every unacknowledged
  message itself (so a timer or Retry run sees them too), lists them in the prompt (`{messages}` in the prompt file,
  else in the footer), keeps them on the run (`input.mail`) and acknowledges them (`job_seen` kind `mail`) only when it
  ends done or needs-alex. Retries: `failed` / session-`blocked` runs 15 min, 1 h, 4 h after the last; the fourth bad
  run in a row flags the job failing (one push) and automatic retries stop, but for a daily one (3b). Preflight-`blocked`
  runs are rechecked (repairs included) every pass and fire when the check passes; an hour blocked flags failing. No
  STATUS line: never rerun. A stopped run's mail waits for Retry. A pass whose mail search ran clean with nothing to do
  checks the job in (as the retired mailwatch did; MTD-5dwci3), so a quiet mail job is not `stale`. `health.json` gets `triggers` ({job: {action, why}})
  and `timers` (what the sync changed); `todo-jobs status` prints them.
- **Follow-ups, answers, daily retry** (3b, MTD-nfuduz; `jobtrig.py`). A follow-up (`job_due`: a run's `DUE:` lines, or
  `todo job due`) fires the job when due (a bare date at 09:00 local), never sooner than 2 h after its last run ended.
  The run lists it in the footer marked `(due now)` (`input.due`); a done / needs-alex run that repeats it unchanged has
  it dropped (a step says so), so a copied line cannot loop. Alex's answer to an `Ask Alex:` ticket in the job's
  Pebble project (`tickets`, else `cwd`; the nearest `.pebble` above) fires the job with reason `answer: Alex answered
  ID (title): <answer>`: an answer = ticket open, last comment `Alex (in the to-do app): ...` (read from
  `.pebble/issues.jsonl`, no `pb`), given after the job was registered (`extra.answers_since` overrides). The run lists
  the answers in the footer (`input.answers`; act, comment, close) and acknowledges them like mail (`job_seen` kind
  `answer`, key `ID@<answer time>`, so an answer given again after Take back is new). `ZZ test` tickets reach only `zz*`
  jobs and real ones only real jobs. Several managed jobs in one project: the one whose run filed the ticket, or the one
  job whose runs created it (two jobs running at once: neither counts), else the one named in it in backticks, else the
  one job whose own `cwd` is in that project (`health-billing` over `clinic-bill` in `health/billing`), else the oldest. A failing job (out of retries) is retried once a day, 24 h
  after its newest bad run; meanwhile its new mail, answers and follow-ups wait for that retry, which gathers them all.
  `todo-jobs poll --dry-run` lists answers and marks due follow-ups.
- **Schedules** (3a; `magictodo/jobtimer.py`): `--every` (Nm dividing 60, Nh dividing 24, Nd, 1w; daily ones at 06:00)
  and/or `--at` (a systemd calendar expression) generate `~/.config/systemd/user/todo-job-NAME.timer` (`Persistent=true`,
  `RandomizedDelaySec`, enabled) and `todo-jobtimer-NAME.service`: managed jobs run `todo-job run NAME --reason
  "schedule (...)"` (exit 75 counts as success), external ones `todo-job wrap NAME -- /bin/sh -c '<--command>'` in their
  folder. `OnFailure=todo-job-unit-failed@%n.service` touches `registry-error` (and logs to `jobs/unit-failed.log`).
  `todo job add/set/retire/resume` and every `todo-jobs` pass sync the files with the registry (only units written by
  the same data dir; a timer is restarted on change, a running service never). `systemctl --user list-timers 'todo-job-*'`
  shows them; `todo job show` prints the timer's next and last run. Tests: `MAGICTODO_UNIT_DIR`, `MAGICTODO_SYSTEMCTL`.
  `--at` takes several calendars separated by `;`; an entry `LABEL=CALENDAR` gets its own pair
  `todo-job-NAME--LABEL.timer` / `todo-jobtimer-NAME--LABEL.service` whose run sees `MAGICTODO_SCHEDULE=LABEL`, so one job
  runs different commands at different times (beancount, mealprep, blackfriday). External services run under a per-job
  `flock` (catch-ups queue) with `KillMode=process` (what the command leaves running survives, as under cron). Since 3k
  (MTD-2hcd56) every former cron job runs this way; table and rollback in `docs/claude-automations-design.md`.
- Saved views are exported to `data/views.json` with every change.
- Per-ref state (what is hidden) is exported to `data/refs.json` with every change.
- Project State docs are exported to `data/states.json` with every change (`docs/project-state.md`).
- Every registry change is exported to `data/jobs.json` (jobs, follow-ups, acknowledged input) and the `.db` copy.

## Weekly review (`bin/todo-review`, `magictodo/review.py`, job `todo-review`; MTD-gvddsp)

Sundays 10:00 (external job `todo-review`, `--at 'Sun 10:00'`) it summarises open tasks and their completion
history (real interval vs the set one, lateness, overdue now, stale one-offs), asks `claude -p` (Haiku, no tools,
JSON only) for at most five suggestions, adds them as tasks in list `review` and sends one push. A suggestion's
`review` field ({"op": "every"|"archive"|"due"|"someday", "task": ID, ...}) is applied by `ops.complete` when it is
ticked, in the same event (undo reverts it); archiving it dismisses it (not suggested again for 8 weeks). It changes
nothing by itself. `todo-review [--dry-run] [--prompt] [--no-notify] [--json] [--model M]`. Details and decisions:
`docs/review.md`.

## Catch up (`todo triage`, `magictodo/triage.py`, job `todo-triage`; todo h87e)

The backlog Alex should have looked at: unread Claude results (`is:unread`) and tasks waiting on him
(`needs:me`). Every hour (external job `todo-triage`) each item not judged before goes to `claude -p` (Sonnet, no
tools, JSON only), which tiers it important (people, money, health, legal, safety), normal, or someday
(tinkering); the tier is written to its priority (high / none / low, source claude), never over a priority Alex
set by hand. The built-in view **Catch up** (`#/catchup`, `g u`) lists them important first.
`todo triage [--no-judge] [--dry-run] [--read-someday] [--all] [--limit N] [--model M] [--json]`. Details and
decisions: `docs/triage.md`.

## Metrics (`magictodo/metrics.py`, `todo metrics`)

Where the Claude quota goes and how the app is used, in its own SQLite database
`~/.local/share/magic-todo/metrics.db` (`todo metrics path`; not exported to Drive; borg backs it up).
Append-only, written by every process; a failed write is printed and never fails what it measures.

| Table | One row per | Written by |
|---|---|---|
| `claude_calls` | `claude -p` process: `kind` (`run`, `reply`, `status`, `sendback` (a worker resumed after a review sent it back), `route`, `bill`, `coord-review` (the coordinator's review call), `coord-intake` (its sizing call for a new task), `coord-followup` (its call on an answered Ask Alex ticket), `coord-replay` (the replay above), `nl`, `job-run`, `job-reply`, `job-status`), `key`/`task`/`job`, `cwd`/`project` (relative to `life/`, or `scratch/<id>`), `model` asked and `main_model` used, tokens (input, output, thinking, cache read/write), `cost_usd` (API-equivalent list price of this process alone; a resumed session's reported running total is in `session_cost_usd`, MTD-k75sc1), `duration_ms`/`duration_api_ms`, `num_turns`, `peak_context`/`final_context`/`context_window`, `compactions` + `compact_pre_tokens`, `subagents` + `subagent_detail` (type, model, what for, tool calls, output tokens), `tools` (counts), `used7d_start`/`used7d_end` (plan's 7-day %, from the usage monitor and the session's own rate-limit event), outcome, `log_stem` (the files in `dispatch/logs/`), `model_usage` and the whole `result_event` | `runner.stream_claude` (tasks, replies, status asks, send-backs, jobs), `route.ask` (routing, billing, `coordinator.ask`), `nl.run_claude` |
| `http` | request the server answered: `method`, `route` (template, e.g. `/api/tasks/{name}`; `static` for the app's files), `path`, `status`, `ms`, `bytes`, `client`, `device` (`phone/android-app`, `phone`, `tablet`, `desktop`, `watch`, `script`), `source` (X-Todo-Source), `user_agent`, `op` | `server.py` middleware `measure` |
| `app_events` | thing the app reports: `view <screen>` (with layout and the filter params' names), `open task`, `app open/hidden/visible` (with seconds in front), `tap <button name>` (with screen; `todo metrics app` lists them under Taps), `gesture swipe-left/swipe-right/long-press/drag-drop`, `error js`, `api error/slow` (client-side route and ms), `perf first-data` (ms since page start, cached or not), `dwell <screen>` (seconds visible) | `web2/src/lib/metrics.ts` → `POST /api/metrics` |

```
todo metrics                     # summary of the last 7 days: by kind, by project, models, costliest sessions, API, app
todo metrics claude --by project # by kind|project|model|day|hour|task; --days N, -n rows, --json
todo metrics models              # cost per model actually used, subagents included
todo metrics top -n 20           # costliest sessions, with peak context and compactions
todo metrics http --by device    # by route|device|day|hour|source
todo metrics app                 # screen views and the like
todo metrics backfill            # load run logs written before metrics existed (idempotent; 145 loaded 2026-11-13)
todo metrics repair-runs         # set each run's cost to the sum of its calls in metrics.db (idempotent; MTD-ngj6kn)
todo metrics attribute           # give scratch folders their billing project (last 30 days; --no-claude: files only)
todo metrics claude --by folder  # where calls ran (scratch/<id> included), not what they were billed to
GET /api/metrics?days=7&by=kind  # the same as JSON
todo metrics usage --days 30     # what the app's Settings > Usage card shows (GET /api/metrics/usage?days=30)
sqlite3 ~/.local/share/magic-todo/metrics.db 'select kind, sum(cost_usd) from claude_calls group by 1'
```

**In the app:** Settings > Usage (MTD-1cgsir, `web2/src/components/UsageReport.tsx`, data from
`metrics.usage_report`): 7 or 30 days; cost by kind and by billed project, each with ~% of a week's quota
(`quota.pct_per_usd`); the costliest tasks and jobs (all runs and replies of one task summed; a task opens
on the Claude screen); peak and average-peak context, compactions, sessions over 200k; the app's screens
(views, minutes in front from `dwell`) and devices (requests with scripts left out, app opens, views, last
seen). The week's meter itself stays on the Claude screen (`components/Usage.tsx`).

Interactive Claude sessions Alex starts himself are not here (they are not the app's); the
`claude-quota-breakdown` skill covers them from the transcripts.

### Which quota our `claude -p` runs use (checked 2026-11-18, MTD-80wfgy)

Every `claude -p` magic-todo starts draws from the **plan's normal 5-hour and weekly limits**, the
same as Alex's interactive sessions. They do not use a separate credit pool.

- **Official.** Help Center, "Use the Claude Agent SDK with your Claude plan"
  (support.claude.com/en/articles/15036540) has two update notes:
  - **2026-06-15:** "We've paused the previously-announced changes to Claude Agent SDK usage …
    Claude Agent SDK, `claude -p`, and third-party app usage still draw from your subscription
    limits." The separate monthly SDK credit that secondary sources report from June was
    announced, then paused before it took effect.
  - **2026-10-07:** Max, Ultra and Team plans now include monthly API credits. Those credits cover
    the SDK and `claude -p` only when they run with an API key from the linked Claude Console
    organization. Signed in with the plan, both "still draw from your subscription limits".
- **Ours.** Our runs are signed in with the plan, not a key. The stream's init event says
  `"apiKeySource":"none"`, and `ANTHROPIC_API_KEY` is not set. The `rate_limit_event` inside a run
  reports the same `seven_day` window and utilization (13% on 11-18) as the usage monitor's
  anchor for Alex's own sessions. After the 11-18 01:00 weekly reset, managed runs spent about
  $267 API-equivalent (the highest cost per session, so resumed sessions are not counted twice).
  Weekly use went from 1% to 13% over the same time, at most 0.045 %/$. That fits
  `quota.PCT_PER_USD` (0.055, backtest range 0.049-0.075) once Alex's own sessions are counted
  too.
- **So nothing changes.** quota.py treats managed spend as part of the weekly plan, and that is
  right. That covers the 90% reserve, the runaway $ caps and the `pct_per_usd` display. The same
  goes for `max_parallel` and the pace line (`pace.py`, display only). If
  Anthropic resumes the June change, add a separate-pool check to `quota.gate`. The sign would be a
  new window or credit field in the stream's `rate_limit_event`, beside today's `seven_day`.
- **Monthly API credits: decided to use them, not built yet** (MTD-u099yj, 2026-11-19). Running
  unattended work with a key from the plan's linked Console org bills the monthly API credits ($100
  Max, $200 Ultra) instead of the weekly limit. When they run out, requests just fail until the next
  cycle; no money unless someone buys credits or turns on auto-reload. Waits on Alex claiming them
  (MTD-xnfdu7; build MTD-y2drxl); facts and the design are in `docs/quota.md` "Monthly API credits".

### Calendar events (`magictodo/calevents.py`, timer `todo-calendar`, every 15 min; MTD-28uk08)

His Google Calendar shows as dim, read-only lines at the top of each day in the week (phone agenda and the
wide seven-column week), so moving a chore can see that Thursday has an appointment. Nothing writes to a calendar.

- **Address:** the calendar's *secret address in iCal format*, read once from Calendar → Settings → the
  calendar → Integrate calendar (revealing it changes nothing in his account). One URL per line in
  `~/.config/magic-todo/calendar-ics-urls` (chmod 600); today it holds his primary calendar ("Work
  Tracking", which is where Pat, Sam, paydays etc. live). Add another calendar by adding a line.
  If the address is ever reset in Calendar, paste the new one there.
- **Fetch:** `todo-calendar.timer` runs `venv/bin/python -m magictodo.calevents` every 15 minutes: it
  downloads each feed and expands it (recurrences included) into `~/.local/share/magic-todo/calendar/<hash>.json`
  for 6 weeks back to 120 days ahead (parsing his 1.4 MB feed takes ~2 s, so requests never parse).
  The secret address is never written there or logged (httpx's INFO line is silenced).
- **Dead feed:** a 4xx or a non-iCal answer drops that feed's events at once; a network failure keeps the
  last copy for 24 h, then drops it. The first failure in a row logs one warning (`journalctl --user -u
  todo-calendar`); the rest are quiet until it works again. `calendar/status.json` has each feed's state.
- **Read:** `GET /api/calendar?from=&to=`, `todo agenda --events`; the app refetches every 15 minutes.

### Rotation (`bin/todo-rotate`, `magictodo/rotate.py`, timer `todo-rotate`, 04:10 daily; MTD-v3cow6)

`todo-rotate [--dry-run]`: `dispatch/logs/` files (raw streams, prompts, stderr) older than 14 days are gzipped
(`.jsonl.gz`; `metrics backfill` reads them) and older than 90 days deleted, except those of a still-open task;
`http` rows older than 90 days are rolled into `http_daily` (per day, method, route, status, source) and deleted.
`work/<task id>/` is only reported (never touched): it may hold deliverables.
`shares/<project>/<task id>/` (parallel jobs) is deleted once its task has been done, archived or gone for 7
days, no run of it is going or has a reply queued, it has no unlanded commits and `sl status` is empty (its own
`links`/`copies` aside); the commits live in the shared store and `share.ensure` remakes the folder if needed.
The rest are listed with why they stay (MTD-ii8tet).

## How long tasks take (`magictodo/timing.py`, `todo timing`)

Measured from what is already recorded, so history counts (docs/timing.md): a Claude job's time is its
`claude -p` sessions (metrics.db); a step of its progress bar gets the session time since the previous
tick; Alex's own tasks are timed when he says (timer or "took"). Predictions: the task's own history,
an estimate corrected by how that estimator usually misses, similar finished tasks, the typical one.

| Command | What it does |
|---|---|
| `todo timing [TASK]` | one task: its measured completions, the prediction and why; a running Claude job's time so far and what its open steps should take. No task: typical times by kind and project, and estimate calibration |
| `todo timing --backtest` | replay history (each one predicted from those before it) and score |
| `todo timing --versions` | replay every committed version of the predictor on the same work, and "as made then" vs today (docs/timing.md, "Is it getting better?") |
| `todo timing --samples [--kind claude\|step\|alex] [-n N]` | every measured completion |
| `todo timer start\|stop TASK` | start (or drop) the timer; ticking the task records how long it took |
| `todo took TASK 20m` | how long its last completion took |
| `todo add/edit ... --estimate 20m` | minutes of work expected (`none` clears); `todo done X --took 20m` |

API: `GET /api/timing` (every open task's prediction), `GET /api/timing/stats`,
`GET /api/tasks/{id}/timing`, `POST /api/tasks/{id}/timer {"on": bool}`,
`POST /api/tasks/{id}/took {"took": "20m"}`; PATCH and POST /api/tasks take `estimate`, done takes
`took`. Skill: `~/.claude/skills/estimating-task-time/`. Dispatch jobs put `--estimate` on their steps.

## Database

`magictodo/store.py` owns the schema. Tables:

| Table | What |
|---|---|
| `tasks` | One row per task: a column per field in `model.FIELDS` (`tags` and `repeat` as JSON text), plus `extra` (JSON) for any other field, so nothing is dropped. Row order = `tasks.json` order. |
| `events` | The event log: `seq` (order), `id time source op task`, and `body`, the whole event exactly as its `events.jsonl` line. |
| `event_tasks` | `(task, seq)` for every task an event touched (its `task` and the keys of `changes`): `store.events(task)`. |
| `runs` | Claude runs (dispatch): `key` (cycle `<task>@<completion or new>`), `task`, `status`, `started`, `finished`, and `body`, the whole record as JSON. |
| `steps` | Every step of every Claude run: `id`, `rev`, `task`, `run` (runs.key), `turn`, `time`, `kind`, `summary`, `data` (JSON). See **The runs API**. After 14 days a tool/thinking/text step's `data` is trimmed (`"trimmed": true`; whole row archived, see **Backups**). |
| `meta` | Key/value: `created` (when, and what was imported), `tasks_rev` (bumped by every task commit; the API's ETag), `live_rev` (bumped by every step and run write; `steps.rev` and `runs.rev` hold the value of their last write, which is how `/api/events` finds what changed), `dispatch.*` (e.g. `cap_noted`). |

| `ref_state` | Per-ref state (migration 25, todo v11m, `magictodo/refs.py`): `ref` (`kind:id`), `scope` (`''` every device, or phone/tablet/desktop for chrome), `hidden`, `state` (JSON: since Panes F11 `full` and `pop`, on rows scoped to a layout class; see `PUT /api/refs`), `updated`; one row per ref and scope that differs from the default. Exported to `data/refs.json`; `meta.refs_rev` drives the `refs` event. |
| `project_state` | One State doc per project's main copy (migration 22, MTD-eo2dia): `body` (markdown), `updated_at`, `run`/`task` last folded in, `node` (main copy commit then), `cost`, `pending` (JSON list of jobs ended since), `error`/`error_at`. Exported to `data/states.json`; see `docs/project-state.md`. |
| `jobs`, `job_due`, `job_seen` | The jobs registry (schema 5, 2026-11-10; see **Jobs**). `runs.job` / `steps.job` name the job of a run or step (NULL for dispatch tasks). |

Schema version 2 (2026-11-09) added `tasks.capture` (JSON or NULL; see **Capture**). Version 3 (2026-11-09)
added `steps` and `runs.rev`. Version 4 (2026-11-09) added `tasks.position` (REAL or NULL; see **Order**). Version 5 (2026-11-10) added the jobs tables. Version 10 (2026-11-13) added `tasks.priority` (TEXT or NULL).

**Adding a table or column:** append a list of SQL statements to `MIGRATIONS` in `store.py` (never edit
one that has shipped). `PRAGMA user_version` is the number applied; the first open of the store by any
program runs the missing ones in one transaction. Write to the database only inside `store.write()` (a
`BEGIN IMMEDIATE` transaction; nested calls on the same thread become savepoints), or through
`transaction()` (tasks + events) and `dispatch_state()` (runs). `tests/test_store.py` covers import,
export, nesting and migrations.

**First open (`Store._init`, MTD-vpdza5):** once per `Store`, under a thread lock. A database not yet in
WAL (a new one) is switched to WAL and set up under a flock on `todo.db.lock` beside it: two connections
switching at once deadlock, and SQLite fails one at once with "database is locked", busy_timeout or
not (parallel test runs did). A database already in WAL skips the file lock.

**Reading many rows (`store.fetch_all`, MTD-pw99pi, 2026-11-28):** read whole tables with
`fetch_all(conn, sql, args)`, not `conn.execute(...).fetchall()`. Python's sqlite3 lets go of the GIL for
every row it steps, and getting it back waits up to the switch interval behind any busy thread. So with
the server under load, the tasks read took 57 s instead of 22 ms and the runs read 4.6 s instead of 14 ms.
That made every write 2-4 s. `fetch_all` wraps the query in `json_group_array(json_array(...))`, so SQLite
returns a single row, and gives back rows that act like `sqlite3.Row` (`r[0]`, `r["id"]`, `dict(r)`). The
limits: REAL comes back to 15 significant digits (sums can differ by about 1e-16), and it can't carry BLOBs.
Other steps from the same ticket:
- The server sets `sys.setswitchinterval(0.001)`.
- `Store` keeps the task rows parsed, keyed by `tasks_rev`, the row count, the max rowid and the file's
  inode. Inside a write, the new rows count only after COMMIT.
- `transaction()` writes back only the tasks whose dict changed. `==` here treats 1, 1.0 and True as
  equal, so a type-only change isn't written; nothing makes one.
- Run views for one task (`runs.find_task`, `one_run_view`, `step_counts(task)`, `last_steps(task)`)
  read that task's rows only, not every run.

With 4 tight pollers running, p50 went from 3.5 s to 0.39 s for add, 2.75 s to 0.75 s for done and
5.0 s to 0.5 s for seen. On a quiet server: add 0.1-0.6 s, done 0.1 s, seen 0.03 s. What's left of an
add's time is mostly waiting at `BEGIN IMMEDIATE`, because another process is inside `dispatch_state()`:
about 200 ms of reading every run while holding the write lock.

Look inside: `sqlite3 ~/.local/share/magic-todo/todo.db 'select key, status from runs'` (read-only
queries are always safe; WAL lets them run beside writers).

The v1 JSON files moved in on 2026-11-09 (`magictodo/migrate_v1.py`); originals and the old dispatch
`state.json` are in `_archive/v1-json-store-2026-11-09-2043/`, and a copy of `data/` from just before
is in `~/.local/share/magic-todo/backup-pre-sqlite-2026-11-09-2041/`.

## Android app (`android/`)

Package `com.magictodo`, label "To-do": the web app full screen in a WebView, which later tickets
give widgets, a capture dialog, a quick-settings tile and a watch app (design: `docs/design-v3-phone-watch.md`
section 4). Gradle project copied from `devtools/wear/noisedose` (AGP 8.6.1, Kotlin 2.0.20, debug-keystore
signing from `gradle.properties`): `:core` (pure Kotlin: `ApiClient` with the token header, both base URLs,
`X-Todo-Op`, `X-Todo-Source: android`; `ServerPicker`; `Routes`; JVM tests), `:mobile` (the app), `:wear` (the watch app, same
applicationId and signing key; see **Watch app** below).

**Nothing generated lands in Drive.** `android/run` sets Gradle's build directories and project cache under
`~/.local/share/magic-todo/android-build/` (`MTD_ANDROID_BUILD` overrides). `local.properties` is not committed.

| Command | What it does |
|---|---|
| `android/run build` | release APK (debug-signed): `.../android-build/out/mobile/outputs/apk/release/mobile-release.apk` |
| `android/run test` | `:core` tests against a temp seeded `bin/todo-server` (never the live data) |
| `android/run wear-emulator start\|stop`, `install-wear-emulator`, `wear-shot NAME` | headless round Wear AVD `WearOS_Large_450` (454 px, API 34), `:wear` on it, screenshots into `android-build/shots/` |
| `android/run install-watch` | connect-watch's `connect.sh`, then `:wear:installRelease` by serial (not debug: slow on this watch). Exit 3 if the watch is not on adb. Re-lock: `unlock.sh watch --lock` |
| `android/run install-phone` | by serial (Pixel 8), unlock, `installRelease`, hand the app the URLs and `~/.config/magic-todo/token`, open it, screenshot. Exit 3 if the phone is not on adb. Re-lock afterwards: `devtools/wear/noisedose/tools/unlock.sh phone --lock` |
| `android/run emulator start\|stop` | headless AVD `MagicTodo_API34` (Pixel 8, API 34: the API 30 `Pixel_Phone` has WebView 83, too old for the app's JS) |
| `android/run server start\|stop\|url` | the temp server for the emulator |
| `android/run install-emulator`, `shot NAME`, `shots` | install on the emulator (adb reverse, so the page is on `localhost`, a secure context where the service worker runs), screenshots into `android-build/shots/` |

How it behaves:
- **Config.** `install-phone` sends `am start -a com.magictodo.CONFIGURE --es tailnet_url ... --es lan_url ... --es token ...`;
  the app keeps them in private storage and accepts only our own hosts (any app can send the intent, and the token
  goes with it). No config: a paste screen asks. A 401 from `/login` asks again.
- **Address.** Probes the tailnet HTTPS URL, then `http://192.168.1.40:8377` (cleartext allowed for that address,
  `localhost` and `10.0.2.2` only); offline it opens the last one that answered, so that origin's service worker
  opens the saved list. Signs in once by loading `/login?token=...` (the ten-year cookie).
- **Screen.** Black, edge to edge; the page sits between the bars and above the keyboard. Back follows the hash
  routes, then leaves. Links off the site open in the browser. The WebView is paused with the activity.
- **Deep links.** `magictodo://open#/today/t/<id>` or `am start -n com.magictodo/.MainActivity --es route /today/t/<id>`.
  Permalinks too: `magictodo://open#/i/task/<id>` (`core` `Routes.hash`; `!'()*` in an id are percent-encoded, not refused).
- **Panes in the app** (MTD-09yk2b, docs/design-panes.md F7). The page talks to the shell through `window.MagicTodoAndroid`
  (`MainActivity.Bridge`, `web2/src/lib/android.ts`; our own pages only). Full screen (`?full=1`) also hides the
  system bars (immersive; a swipe from the edge shows them for a moment) and is offered on every layout in the app.
  **Pin to home screen** replaces Pop out (one WebView, one window): the launcher's own dialog adds a shortcut named
  after the item, lime glyph on black, that opens `magictodo://open#/i/<kind>/<id>` (the item beside its list, not
  full screen). **Copy link** copies the permalink and opens the share sheet. An app older than this one behaves as a
  browser (Copy link through the clipboard, no Pin). Verified on the emulator 2026-11-25.
- **Capture dialog and outbox** (MTD-gdncmd). `CaptureActivity` is a bottom sheet over whatever is showing (keyboard up at
  once, draft saved on every change and restored, a Today chip, a List chip filled from the lists the server last
  reported, an "! Important" chip (sends `priority:"high"`), Add and ✦ Claude with the last used ringed, hardware Enter sends with it; touch Enter is a new line;
  one haptic tick on send, never a sound; `showWhenLocked`, and it shows nothing from the list). Entry points: quick-settings tile "Add to-do" (`CaptureTile`; Alex adds it by hand,
  MTD-gqabph), launcher shortcuts Add task / Claude job (static: `com.magictodo.ADD` / `.CLAUDE` on `CaptureActivity`), then
  dynamic ones (`ViewShortcuts`, MTD-zo3sri): the first of Alex's own pinned saved views, Needs you (`route /claude`), his other
  pinned views (up to three in all), then Today (`/today`). Launcher3-based launchers (Pixel, Nova) show four and keep at least
  two dynamic ones, so the long-press menu is Add task, Claude job, This week, Needs you (Needs you was static until todo 3vcr
  found Nova dropping it, 2026-11-27); the rest show in Nova's search card.
  Each opens the view's route as the web app's pins do (`core/Views.kt` `ViewLinks.route`: `/cal?q=..&v=week&view=This+week`, `/all?..`).
  Set from every changed glance (`views`) and, at most every 10 minutes, from `GET /api/views` when the app comes to the front; Share (`SEND` and `SEND_MULTIPLE` of any type through two aliases, "To-do" and
  "To-do: Claude"; subject and text land in the box after any draft), selected text ("Add to To-do", `PROCESS_TEXT`).
  **Shared photos and files** (MTD-nf2d90): each is copied at once into the app's storage (`files/shared/<random>/<name>`;
  the share's read grant ends with the sheet), shown as a chip above the others (tap: take it off), kept like the draft until
  sent. The title is the typed or shared text, else the file name ("a.jpg and 2 more"). Send queues the capture, then one
  `attach` row per file (`POST /api/tasks/ID/attachments`, streamed from the copy, which is deleted once sent or refused),
  then for ✦ Claude an `assign` row (`PATCH {"assignee":"claude"}`), so a job never starts without its files; offline they all
  wait in the outbox. If the server gives the capture another id (taken), the rows behind it are pointed at that one; a refused
  capture drops them with it. 1 GB per file. The JVM can't send PATCH, so `ApiClient` sends it as POST with
  `X-HTTP-Method-Override: PATCH`, which the server routes as the PATCH (that header and method only).
  `am start -n com.magictodo/.CaptureActivity -a com.magictodo.ADD` opens it from adb.
  Every send is first a row in `outbox.db` (`core/Outbox.kt`, the SQL shared with the JVM tests), then `SendWorker`
  (WorkManager, expedited, network required) posts rows in order with `X-Todo-Op` and `X-Todo-Source: android`
  (captures carry the id and time made on the phone): a 4xx drops the row and shows one silent notification, a network
  error or 5xx keeps it and everything behind it and retries; unsent after an hour, one silent notification says how many wait.
  When something was sent and the WebView is showing, the page gets an `online` event and refetches. `/api/capture` takes
  `due` for the Today chip. `install-*` grant POST_NOTIFICATIONS over adb. Tests: `android/run test` (`OutboxTest`: order,
  once against the temp server, rows kept across a restart, 4xx dropped, network error kept; `OutboxFilesTest`: a capture's
  files and handoff in order, retargeted, dropped with a refused capture, and a file landing on its task on the temp server).
- **Verified 2026-11-13** (MTD-f7a1t0), screenshots in `docs/android-app/`: Today, a task page and the capture
  sheet on the emulator against a temp server; ticking works; Back closes a task page then leaves the app; with the
  server stopped the app opens on the saved list, a tick and a capture queue ("2 changes saved here") and both
  arrive when it is back (Water plants next due a week on; the captured line exists); and on the Pixel 8, signed in
  on the live list, with a `ZZ test` task appearing live and ticked.

- **Widgets** (MTD-rl9exb; Glance, `mobile/.../widget/`). Two home-screen widgets in the widget picker, "To-do: Add" (Capture) and
  "To-do: Today". Capture, 4x1 shrinking to 2x1 (the "Add a task..." text goes): the bar opens the capture sheet (`ADD`), the star
  opens it for Claude, the count ("3 · ✦2", "3", "0") opens the app on Today. Today, 4x3 and resizable, scrolls: header "Today n · ✦ m"
  with + and the star; rows from `/api/glance`, `needs_you` first (amber star, tap opens `/claude/t/<id>`), then due in the server's
  order with a late pill ("12d"), titles up to two lines. The circle completes the task through the outbox (`done`, with `expect_due` for a
  repeating one), the row greys and says Undo for 5 s (Undo deletes the still-queued `done`, or sends `undo` if it already went); the title
  opens `/today/t/<id>`. The footer says "updated 14:05" once the data is over 30 minutes old and "Can't reach the list" after a failed
  refresh with data over 2 hours old. The glance, its ETag and the ticks are files in the app's `filesDir` (`GlanceStore`), so a widget draws
  at once after a reboot. Refresh (`WidgetRefresh`, a conditional GET): after every outbox send, when `MainActivity` resumes, 5 s after a
  tick, and every 15 minutes by WorkManager. Rules (model, footer, tick state machine) are in `core/Widget.kt`, tested in `WidgetTest`.
  `am start -n com.magictodo/.PinWidgetActivity --es which today|capture` asks the launcher to add one (adb tests; the launcher's own
  dialog confirms). Placing them on Alex's phone is MTD-gqabph.
  **A view on the Today widget** (MTD-zo3sri): reconfigure it (long-press, the pencil or Settings; configuration is optional, so a
  new one starts on Today) and `WidgetViewActivity` lists Today and every saved view (from `GET /api/views`; the cached glance's
  pinned ones when offline). The choice is kept per widget id (`WidgetViews`, prefs `widgets`); the widget then draws
  `GET /api/glance?view=NAME` (its own cached file and ETag, fetched with the plain glance), header "This week n", no needs-you
  rows, a later row's day ("Sat", "Dec 3") where the late pill goes, completed rows greyed and not tickable; header and titles open
  the view in the app. `am start -n com.magictodo/.widget.WidgetViewActivity --ei appWidgetId N` opens it from adb. Screenshot:
  `docs/android-app/widget-this-week.png`. Screenshots: `docs/android-app/widgets-*.png` (emulator, temp server:
  0, 4 and 30 due, tick then Undo, a narrow Today, Capture at 2x1). Not covered: the needs-you rows on a real server (no job handed back
  in the temp data; the model is unit-tested) and a 2x3-wide Today beside other widgets.

### Watch app (`android/wear/`, MTD-utex1e)

Speak a task from the watch face; Claude takes it by default (design: `docs/design-v3-phone-watch.md` section 5).
Plain Views (no Compose), `play-services-wearable`, tile and complication libraries as in noisedose.

- **Entry points.** Complication `AddComplicationService` (SHORT_TEXT: `+`, with "N due" as title once something
  is on the cached glance (`WatchSettings.dueCount`); MONOCHROMATIC_IMAGE and SMALL_IMAGE: the plus icon), tile
  `AddTileService` (top: one lime "+ Speak" button; bottom line "To-do" until a glance arrives, then "N due" or "N due · ✦ m" (m = jobs waiting on Alex); a tap on that line opens the list), the complication and the Speak button start `CaptureActivity`.
  Alex places them (MTD-lo4rqb). The launcher icon opens `ListActivity` (the list on the wrist, below); Settings is its last line.
- **`CaptureActivity`.** System voice input at once (`RecognizerIntent`, free form), then the confirm screen: header
  "✦ Claude 3", the words, a ring that empties in 3 s and then sends to the default target, and Mine / + / ✕. Mine: plain
  task now. +: another sentence appended, ring restarts. ✕: discard with a 3 s Undo (grey ring). Touching the words holds the
  ring, touching again goes on; a tap on the header sends now; leaving the screen (wrist down) during the countdown sends.
  After sending: one haptic tick (`CONFIRM`, never a sound) and "✦ Sent" for a second; "Saved on the watch" (2.5 s) when no phone
  node answers. No recognition result or no recogniser: "Didn't catch that" with Type (watch keyboard) and Close.
  The rules live in `core/WatchCapture.kt` (`CaptureMachine`, tested in `WatchCaptureTest`).
  `am start -n com.magictodo/com.magictodo.wear.CaptureActivity --es text '...'` skips the voice input (adb tests).
- **Settings (two rows).** Send to Claude / Mine; countdown 3 s / send at once / wait for a tap (never sends by itself; the
  words are kept as a draft if the screen is left and come back next time).
- **Never lost.** `WatchCaptures.save` writes the capture to the watch's `captures.db` (the same `Outbox` class), then puts
  `/captures/<op>` `{text, assignee, time}` on the Data Layer, which Play services keeps until the phone is back. On the phone
  `WatchCaptureListener` (manifest, woken by the item) turns it into an outbox row with `source` `watch` and the op as
  `X-Todo-Op` (`Outbox.watchCapture`: `INSERT OR IGNORE` on the op, so redelivery changes nothing), kicks `SendWorker`, which
  sends it with `X-Todo-Source: watch`; once the server has answered (2xx, or a refusal) the phone deletes the data item, and
  the watch's `WatchListener` drops its copy. `SendWorker` also sweeps `/captures/` for items the listener missed. `assignee`
  `claude` for Claude, left out for Mine. The outbox table gained a `source` column (migrated in place).
- **Verified 2026-11-13.** `android/run test`: `CaptureMachineTest` (default sends to Claude after 3 s; Mine sends unassigned;
  + appends; ✕ then Undo restores; pause during the countdown sends; touch hold; at once; wait for a tap) and
  `WatchCaptureOutboxTest` (against a temp `bin/todo-server`: a watch capture is one task with `capture.source` `watch` and
  assignee `claude`, Mine has none, a repeat is answered by the op replay and applied once). Round headless emulator
  (screenshots in `docs/android-app/wear-*.png`: settings, confirm short and long, discard with Undo, keyboard, saved on the
  watch, the tile). On the real Pixel Watch 5 + Pixel 8, live server: four `ZZ test watch capture ...` captures typed through
  the `text` extra and sent with Mine each arrived once, `capture.source` `watch`, no assignee, 0.6 to 0.7 s from the tap to
  the task existing (polled from the desktop over the LAN, adb tap included); archived afterwards. Not tested: the real
  voice recogniser (never speak in a test), the watch capture with the phone out of range, a Claude-assigned capture on the
  live server (a real job).
- **Putting the tile on the watch without Alex's hands** (todo spy7, 2026-11-15): installing the app does not add the tile
  to the carousel. Over adb (first install only; never on reinstall; the carousel is Alex's (todo x41j); reinstalls and updates must never add it): `adb -s <watch> shell am broadcast -a com.google.android.wearable.app.DEBUG_SURFACE --es
  operation add-tile --ecn component com.magictodo/.wear.AddTileService` (answers `Index=[0]`: first tile left of the
  face). Whether it is in the carousel: `dumpsys activity services com.magictodo` shows a `ServiceRecord` for it only
  once it is bound. Screenshot `docs/android-app/watch-real-tile-added.png`. A ZZ capture started with the `text` extra
  and left to the ring went to Claude with History source `watch` (stopped and archived at once).
- **Tiles that drop out of the carousel** (todo yszp, 2026-11-26): the new watch never got the Chat tile, and other
  tiles vanished without any install or adb call. `~/.claude/skills/connect-watch/tile_guard.sh` runs on every watch
  connect and puts the Chat and Add tiles back (list in `tiles.conf` beside it); it logs the carousel to
  `~/.local/state/wear-adb/tiles.log`. The `dumpsys activity services` check above is wrong on the new watch (a tile
  that is in the carousel shows no `ServiceRecord`); read the carousel as the connect-watch skill says ("Tiles").

### The list on the wrist (`ListActivity`, MTD-m8hzk7)

What is worth a tap on the wrist, and nothing else (design-v3 section 5): jobs waiting on Alex, what is due, a last line.

- **The glance on the watch.** Whenever the phone's cached `/api/glance` changes (`WidgetRefresh.fetch`, also a 304, so the age
  stays true) `WatchSync.push` puts a small `/glance` item `{json}` on the Data Layer (`core/WatchList.kt`
  `WatchGlance.compact`: `fetched`, `due_n`, `running`, `finished_n`, at most 15 `due`, 5 `needs`, 5 `fin`, 8 `week` rows; titles 80 characters,
  questions 300). `WatchListener` stores it (`WatchSettings.glance`) and redraws the tile and the complication, so the list,
  tile line and complication number all come from the same cache. The watch never polls and never calls the server. Opening
  the list sends the phone a `/refresh` message (`WatchCaptureListener.onMessageReceived`: fetch, then push). A phone with no
  widget still fetches once a watch has talked to it (`Prefs.watchPaired`). A list older than 30 minutes shows "updated 14:05".
- **The list.** `Needs you` rows (amber star; a tap shows Claude's question, **Reply**, **Open on phone** through
  `RemoteActivityHelper` to `magictodo://open#/claude/t/<id>`), `Due` rows (late pill; the circle completes at once and the row
  becomes a struck-through line with a 4 s **Undo** chip; a tap on the title: Done / Tomorrow), `This week` (the saved view's
  next rows from the glance's `week`, with their day, tickable the same way, not counted as due; MTD-zo3sri; screenshot
  `docs/android-app/watch-this-week.png`). The server sends the coming days first and the overdue leftovers (upkeep,
  which `Due` leaves out) after, each with its late pill instead of a day, so a pile of late chores can't push the
  week past the phone's cut of 8 (todo f4k8; real watch: `watch-this-week-real.png`, `watch-this-week-overdue.png`),
  then "✦ n running · m finished"
  (a tap opens the first lines of the finished jobs and marks each seen). Model: `WatchListModel`, tested in `WatchListTest`.
- **Ops.** Every action is a data item `/ops/<op>` `{kind, id, text, expect_due, time}` (`WatchOps`); the phone's
  `WatchInbox` turns it into an outbox row with `source` `watch` and the op as `X-Todo-Op` (done, snooze tomorrow, undo, reply,
  seen), sends it, and deletes the item. Done is held 4 s on the watch (`WatchOpQueue`): Undo in that time sends nothing; leaving
  the screen sends every held tick at once; the held ticks live in the watch's storage, and a row stays hidden until a glance
  newer than its send arrives. Repeating tasks send `expect_due`.
- **Reply.** `CaptureActivity` with `reply_to`: the same voice input, confirm ring and keyboard fallback, header "↩ Reply" (no
  Mine); on send, `POST /api/tasks/<id>/reply`. `am start -n com.magictodo/com.magictodo.wear.CaptureActivity --es reply_to ID --es text '...'`
  skips the voice (adb tests; never speak). `am start -n .../com.magictodo.wear.ListActivity --es glance '<compact json>'` stores
  a glance as if the phone had sent it (an emulator has no phone).
- **Verified 2026-11-13.** `:core` tests (list model from a glance, caps, age, tick hiding; done then undo within 4 s sends
  nothing, done is sent once, restart keeps the queue). Round headless emulator against a temp server (screenshots
  `docs/android-app/wear-list-*.png`, `wear-needs-*.png`, `wear-reply-confirm.png`, `wear-tile-counts.png`): a tick on a `ZZ test`
  task shows the Undo chip and the row leaves; the logged op (log tag `MTDOP`, for bridging a phone-less emulator) replayed
  against the temp server completed the task once, twice replayed still once; a typed reply reaches the confirm ring and logs
  `POST /api/tasks/<id>/reply`. Not verified: Data Layer both ways and `RemoteActivityHelper` (no phone paired in the emulator),
  real devices (see below).
- **Verified on the real devices 2026-11-13** (Pixel 8 + Pixel Watch 5, live server; shots `docs/android-app/watch-real-*.png`,
  `phone-real-open-from-watch.png`): the phone's glance reaches the watch over the Data Layer and the list shows it (Needs you,
  Due); a tick on `ZZ test wrist tick` showed the Undo chip and completed once (History source `watch`); the hand-back of a
  haiku `ZZ test` job shows under Needs you, and Reply typed on the watch keyboard (`adb input text`) landed as a `message`
  step and the session continued; **Open on phone** (`RemoteActivityHelper`) opened the job on the phone. Gotchas: Reply opens
  the system speech screen first (it returns "Didn't catch that" with no sound, then **Type** gives the app's own field); in
  Google's keyboard sheet the send tick did not respond to adb taps, so with the app field focused and the keyboard dismissed
  (BACK) `input text` then OK works. Not checked: tile counts, the finished-line open.

## Code

- `magictodo/dates.py`: due expressions and intervals.
- `magictodo/recur.py`: `next_due()`.
- `magictodo/model.py`: fields, tree helpers, visibility (`is_active`, `is_due`), name resolution.
- `magictodo/store.py`: the SQLite database (schema, migrations, transactions, the event log, Claude runs) and the export to `data/`.
- `magictodo/migrate_v1.py`: the one-time move from the v1 JSON files (done 2026-11-09).
- `magictodo/snapshot.py`: `bin/todo-snapshot` and `todo restore`.
- `magictodo/ops.py`: the primitives (add, complete, undo, edit, move, archive...): one event each, inside an open transaction. Pollers that already hold a transaction (keepsync, dispatch) call these.
- `magictodo/actions.py`: task writes as a person makes them, the layer both front ends call (docs/cli-parity.md). Each takes `(store, source, ...)` with names, date words and `None` to clear, runs one transaction and returns `(data, events)`: `data` is the API's JSON body. `add`, `edit` (the PATCH field vocabulary, `EDIT_FIELDS`), `move` and `capture` take the route's body as a dict; `complete`, `undo`, `snooze`, `unsnooze`, `archive`, `unarchive`, `unorder`, `revert` take plain arguments. A task route and its `todo` command are thin wrappers around the same action.
- Errors (`model.py`): `TodoError` (400), `NotFound` (404: no such task or event) and `Conflict` (409: an ambiguous name, with `candidates`; already undone; changed since). `server.error_response` is the one place they become HTTP statuses; the CLI prints `todo: <message>` and exits 1. `server.ApiError` (its own status) is left only in `pebble.py` and `runs_api.py` until their refactors.
- `magictodo/views.py`: `today()`, list filters (`select`), tree order, and the task reads as the API sends them: `list_rows(store, td, **filters)` (`GET /api/tasks`), `task_detail(store, name)` (`GET /api/tasks/{name}`: the task plus `path`, `root`, `ancestors`, `subtasks`, `completions`, `artifacts`, `waits_on`, `blocks`, `chats`), `summary(store, td)`, `glance` and `ask_count`. `todo list|show --json` prints the same body as the route (`list` is `{version, today, tasks}`, no longer a bare array).
- `magictodo/cli.py`: argument parsing and output. Task writes map flags onto the action's arguments (`none` means `None`) and print the action's `data` with `--json`.
- `magictodo/server.py`: the FastAPI app (`create_app`) and `bin/todo-server`.
- `magictodo/nl.py`: `bin/todo-nl` (phrase -> `claude -p` -> todo commands -> phone notification), run by hand only.
- `magictodo/keepsync.py`: `bin/todo-keep`, the Keep mirror. `sync()` runs against a small `Note` interface; `tests/test_keepsync.py` uses a fake one.
- `magictodo/dispatch.py`: `bin/todo-dispatch` (Claude-assigned tasks -> `claude -p` in a transient unit -> streamed steps, result, completion, notification; replies with `--resume`).
- `magictodo/runner.py`: the session dispatch runs on (and Claude jobs will): transient unit, `claude -p` stream-json into steps, STATUS outcome, replies, Stop. What a run is for is a `runner.Owner`; dispatch's is `dispatch.Tasks`.
- `magictodo/pebble.py`: the Pebble view: project scan, pb reads and their cache, Ask Alex answers, `/api/pebble`.
- `magictodo/route.py`: routing a new Claude task to a project folder (or a new project, or scratch) with one cheap `claude -p`; `dispatch.route_new` applies it.
- `magictodo/runs.py`: Claude runs, shared by the routes and the CLI (`run_view`, `list_runs`, `activity`, `job_activity`, `reply`, `mark_seen`, `stop`, `follow`; same `(store, source, ...) -> (data, events)` shape as `actions.py`).
- `magictodo/runs_api.py`: the runs routes only (`/api/runs`, activity, reply, seen, stop, files, `/api/events`), registered by `server.py`.
- `tests/test_parity.py`: every `/api` route must map to a `todo` command or be listed app-only (docs/cli-parity.md).
- `magictodo/capture.py`: capture (save at once, exactly as typed).
- `magictodo/review.py`: `bin/todo-review`, the weekly review of stale tasks (`docs/review.md`).
- `magictodo/triage.py`: `todo triage`, the backlog sorted by importance for the Catch up view (`docs/triage.md`).
- `magictodo/nlguard.py`: the hook that lets todo-nl's Claude run nothing but `todo`. See `docs/voice.md`.
- `web2/src/`: the web app (`data/` API client, live list, store and selectors; `screens/`, `components/`); built into `web2/dist/`. `tests/test_web.py` drives it in headless Chromium.

## Sharing on GitHub (`tools/export_shareable.py`, `tools/share_invite.py`; todo nq0d)

The repo itself never goes to GitHub: its history and docs hold personal details. What goes out is a
scrubbed snapshot in its own repo, public repo `you/magic-todo` (private 2026-11-28, made public at Alex's word the same day).

- `venv/bin/python tools/export_shareable.py -m "what changed" --push` writes the committed tree
  (`sl cat -r .`, so uncommitted work stays home) to `~/.local/share/magic-todo/github-export`, drops
  `EXCLUDE` (tickets, CLAUDE.md, `_archive/`, screenshots, dated analyses of Alex's own data), swaps
  personal names, paths, hosts and private topics for stand-ins (`REPLACE`: Alex -> Alex, `/home/you`
  -> `/home/you`, `example` -> `example`, ...), then refuses to commit or push if any `FORBIDDEN`
  string survives or `gitleaks` (`~/.local/bin/gitleaks`, release binary) finds a secret. Each push adds
  one commit by `magic-todo <magic-todo@example.invalid>`, so friends can `git pull`.
- `REPLACE` matches substrings, not words, so identifiers (`needs_alex`, `askAlex`) change together
  with strings; the export's own `pytest` passes after the swap. A new personal word in code or docs:
  add a `REPLACE` pair and a `FORBIDDEN` pattern, rerun.
- Anyone can read and clone it: `git clone https://github.com/you/magic-todo.git`. To let someone push:
  `venv/bin/python tools/share_invite.py add --write GITHUB_USER`
  `list`, `remove USER`. Uses the token in `~/.git-credentials`.
- The export adds `README-FIRST.md` for friends: what it is and how to start it.
