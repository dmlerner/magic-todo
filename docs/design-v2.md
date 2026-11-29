# Magic to-do v2: design (decided 2026-11-09)

Alex's instruction: "you tell me what design you want, erring on the side of beautiful
useable power UI, not minimize tokens", then "take me out of it, just get it done". So agents
make the design calls here themselves; do not file `Ask Alex:` tickets for taste questions.
Pick the better-looking, more capable option and write down what you chose.

## Decisions

- **Own app, not Donetick.** Donetick (tried 2026-11-09, files left in
  `~/.local/share/donetick-trial/`, service stopped) has good chore screens but can never show
  Claude jobs with live progress and replies. Borrow its layout ideas: Overdue / Next up groups,
  "14 days ago" badges, one-tap done, a task page with Done / Skip / history.
- **One SQLite database is the single source of truth**: tasks (chores, reminders, Claude
  jobs, subtasks), the event log, Claude runs, every step of a run, messages between Alex and a
  run. It lives at `~/.local/share/magic-todo/todo.db` (a live SQLite file inside the synced
  Drive folder risks corruption). Drive backup: `data/` gets an export after changes or at least
  daily (`tasks.json` + `events.jsonl` in today's format, plus a `.db` copy made with the
  SQLite backup API), and `todo-snapshot` keeps working.
- **Pebble stays for code projects only.** The app shows those tickets read-only, gathered from
  a configured list of project folders, and lets Alex answer `Ask Alex:` tickets (a comment +
  reopen through `pb`). Nothing is copied into the database. Built in MTD-sdk845: the folder list is a
  scan of `life/` that keeps running, with folders added or hidden in Settings (README "Pebble").
- **Claude jobs are watchable and answerable in the app.** Runs use
  `claude -p --output-format stream-json --verbose`; each step (assistant text, tool call with a
  one-line summary, result) is stored as it happens and pushed to the UI. The job prompt tells
  Claude to break the work into subtasks under its own task with `todo add --parent` and tick
  them as it goes. A reply box on the task continues the same conversation
  (`claude -p --resume <session id> "<message>"`), also streamed. No Remote Control dependency.
  **Added 2026-11-12 (MTD-2uvfvt):** a new top-level Claude task with no folder is routed once by a
  cheap `claude -p` (haiku, no tools) to the project it belongs to (its folder set, with a note), to a
  new project (the first run sets it up with start-project, minus the Fable relaunch, and hands back),
  or to the scratch folder. Routing never holds a task up and never rewrites it. README "Routing".
- **Capture never loses anything.** One input. Whatever is typed is saved as a task at once.
  Then todo-nl looks at it in the background and may refine it (title, due, repeat, parent,
  assign to Claude, or turn it into an edit of another task), recording what it changed so the
  UI can offer Undo. The separate "say" mode goes away. Voice and Keep use the same path.
  **Changed 2026-11-12:** Alex had the refinement removed (todo task njqt). A capture is saved
  exactly as typed and nothing rewrites it; on the Claude tab it is assigned to Claude.
- **Front end: React + TypeScript + Vite + Tailwind + shadcn/ui (Radix)** in `web2/`, built to
  static files the FastAPI server serves. The current `web/` stays until v2 reaches parity, then
  moves to `_archive/`.

## UI

OLED black (`#000` background) is the only theme. Phone, Android tablet and desktop.

- **Today**: Just added (todo n46f: what Alex entered in the last 24 hours and isn't listed further down, newest first, five, with "added 1 h ago"; its link opens Tasks' Recent view), Important, Overdue, Due today, Next up (the coming week), then No date (Alex's undated tasks, newest first, five then "N more"; todo t43d: a fresh capture was otherwise nowhere on Today). One-tap done with Undo; swipe right
  = done, swipe left = not today. Lateness badges.
- **Tasks** (called Everything until 2026-11-16, todo t43d; route `#/all`; on the phone bar between Today and Claude): lists, tags, a filter box for the tree on screen, filters (repeating, assigned to
  Claude, done), tree with subtasks, drag to reorder / reparent on desktop. A Claude job's subtasks (its progress steps) start
  folded, Alex's own start open; each remembers its fold per device. **Recent** (chip; its own view `#/recent` since UI 5, 2026-11-18, the old `#/all?recent=1` goes there; "Recently added"
  in the desktop sidebar; todo n46f): every task Alex entered (it has a capture record) in the last 14 days, all lists, newest
  first, Claude jobs and done ones too. After any capture from the app the Undo pill says "Added · <title>" with **Open**.
- **Search** (`#/search`, todo b2tb, 2026-11-12; Alex asked for "a general search box"): one box
  over everything the app holds. Every task, open, done and archived (the app already loads them all),
  by title, notes, #tags, Claude's result, the text typed at capture, its parent and its list; and
  the open Pebble tickets of every project by title, description and comments. Every word must
  match, and at least one in the item's own text (parent, list and project only narrow, so
  "dentist" doesn't list every step of "Find a dentist"). Results in groups Tasks / Done /
  Archived / Pebble tickets, 25 each until "Show all"; when the words were found outside the title,
  a line under it shows where (Notes, Claude, Typed, In), words marked. Reached by `/`, the phone's
  magnifier (which on Search itself becomes the palette button, so the palette stays one tap away),
  the desktop sidebar's Search, the tablet rail's magnifier, the palette's "Search everything for …"
  and Everything's "Search everything for …" link under its filter. The text stays between visits.
  Chosen over widening the palette: the palette is for acting and caps what it lists, a screen
  can group and explain results and keeps them while tasks are opened and closed. Client-side only:
  Claude's run steps (activity feed) are not searched; they live on the server, per task.
- **Claude**: Running (live last step, elapsed time), Waiting on you (handed-back jobs and
  Pebble `Ask Alex:` tickets, answerable inline), Finished (result, files produced).
- **Task page**: title, due / repeat / snooze controls, subtask checklist with progress,
  notes rendered as Markdown (results contain tables and links), history, and for Claude jobs
  the live activity feed and the reply box.
- **Capture bar** always reachable (bottom on phone, top on desktop), multi-line, with a small
  "Claude tidied this: …  Undo" line after refinement (removed 2026-11-12 with the refinement).
- **Desktop power use**: three panes (nav, list, detail), command palette (Ctrl/Cmd-K), keyboard
  for everything (the map is below; `?` shows it in the app), multi-select with bulk done / not today /
  move, drag to reorder and reparent (MTD-p6m3zp).

### Keyboard map (web2/src/keymap.ts is the source; `?` shows it)

| Keys | Does |
|---|---|
| `j` `k` (↓ ↑) | next / previous task |
| `e` or Enter | open it |
| Esc | clear the selection, then close the task |
| `/` | The filter box on a screen that has one (Everything, Today, Ready, Blocked); else Search (every task, done and archived too, and Pebble tickets) |
| Ctrl/Cmd-K | command palette |
| `?` | the shortcuts sheet |
| `g t` `g e` `g c` `g m` `g s` | Today, Tasks, Claude, Chats, Settings |
| `g p` `g o` | The open task's parent, its root (top-level) task |
| `x` | done (the selection, or the task under the cursor) |
| `s` | not today… (picker: `t` `w` `n` `3`, or a day) |
| `m` | move to a list, out of its parent, or under a task… |
| `c` | give to Claude / take back |
| `p` | priority: cycles normal, Important, Someday (the selection too; Undo in History) |
| Del | archive (Undo in History) |
| `u` or Ctrl/Cmd-Z | undo this device's newest change that can still be undone |
| `g h` | History: every change, each with Undo |
| `n` | new task (the capture bar) |
| `d` `r` `l` `t` | due / repeat / list / tags editor of the task |
| `a` | add a subtask |
| F2 | rename |
| Space | select / unselect |
| Shift+`j` `k` (↓ ↑) | extend the selection |
| Ctrl/Cmd-A | select every task shown |
| Ctrl/Cmd-click, Shift-click | add one / a range |
| Ctrl/Cmd+↑ ↓ | move up / down in your order (Everything) |
| Ctrl/Cmd+→ | make it a subtask of the one above |
| Ctrl/Cmd+← | out one level (just after its parent) |

Touch: tap the circle = done; swipe right = done; swipe left = not today (back tomorrow, with Undo and
Pick a day); a done task swiped left is archived (todo task bxtt); tap the row = open.
- **Settings**: what exists now (parallel sessions, daily cap, tries, model) plus project
  folders for the Pebble view.
- Installable PWA, live updates (SSE, with polling as the fallback). Offline it keeps working
  (MTD-khk7q7, decided 2026-11-11): task writes go into an on-device outbox (IndexedDB, survives
  reloads) and are sent in order when the server answers, each once (X-Todo-Op). A tick carries its
  own time, so recurrence counts from when it was ticked, and the due date it saw, so a chore ticked
  elsewhere meanwhile is refused, not completed twice. Ids for tasks made offline are chosen on the
  device. Server wins for fields an edit didn't touch. What needs the server's answer (Claude
  sessions, hand order, settings, tickets) stays online-only and says so. README, Web app, Offline.

## What must keep working (the acceptance table in `docs/acceptance.md`)

Completion-based repeats, `bin/todo` as the only write path for scripts and Claude, Keep mirror,
HA sensors and the notification buttons, voice (`todo-nl` limited to the `todo` CLI), parallel
dispatch, `todo-dispatch.path`-style instant start, daily snapshots.

## Verification standard for UI tickets

Run the Playwright tests, and look at real screenshots at 412x915, 800x1280 and 1440x900 of every
screen you touched (see `tests/test_web.py` for how to find the browser). Fix what looks off
before closing. Test tasks are titled `ZZ test ...` and archived afterwards; never touch real tasks.
