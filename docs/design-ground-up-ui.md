# Ground-up UI design: one list, one row, one line

Written 2026-11-18 by the Fable design session Alex asked for: "if we designed from the ground up, what
decisions might we make differently for consistent elegant intuitive power user ui?" Nothing here is built.
This is the proposal that tickets get cut from. `docs/design-v2.md` and `docs/design-v3-phone-watch.md`
stay the record of what exists. File and line references are as of 2026-11-18; check with `grep -n` before
relying on one. Example titles in the wireframes are made up.

## The short version

The app grew one screen at a time, and each screen brought its own list code, its own row, its own find
box, its own reply box and its own words. The data underneath is already uniform: almost everything is a
task. This design makes the surface as uniform as the data, with seven mechanisms.

1. **Views are data.** Every destination that lists things (Today, Tasks, Claude, Chats, Calendar, Ready,
   Blocked, History, each list, each tag, each saved view) is a record: a filter, sections, a sort, a
   layout. One engine draws them all.
2. **Navigation is pins.** The phone bar is the first four pinned views plus the add button. The sidebar
   is every pin in the same order. Changing the bar is a drag, not a code change.
3. **One row.** A status glyph, a title, one second line, one "when". It replaces thirteen row components.
4. **One detail.** A fixed order of parts (properties, notes, subtasks, conversation, files, history) and
   one composer at the bottom. A page when the window is narrow, a pane when it is wide.
5. **One verb table.** Each verb has one name, one key, one CLI word and one inverse. The keys, the
   palette, the long-press sheet, the selection bar, the swipes, the CLI help and History's undo labels
   are generated from it. Every verb works on a selection.
6. **One line.** One input finds, goes, runs verbs and picks values, with its mode shown. It replaces
   eight inputs.
7. **One word per concept.** Snooze, Needs you, Unread, Question, Reply, Give to Claude, List, Calendar,
   Files.

What does not change: the store, the CLI commands, the API routes, capture saving exactly what was typed,
chats living only on the Chats page, the colours and typefaces, and every address already bookmarked or
sent in a notification.

Extended 2026-11-18 by `docs/design-skimmable-output.md` (todo cyfk): Claude's text is drawn as a *brief*
(gist, then "for you", "next" and "changed" open, everything else folded by its heading), older messages
fold to their gist, and find, filter and "Chat about this" work the same on one item as on a list. It adds
tickets 13b, 15b and 17b to section 6.

## 1. Diagnosis

### 1.1 What the app is used for

From `bin/todo metrics` and `docs/usage-and-streamlining-2026-11-16.md` (five days of use unless noted):

| Measure | Number |
|---|---|
| Screen views | 484, of which 414 (86 %) on the phone |
| Phone views by screen | chat 183, Claude 106, Today 78, Tasks 23, Search 15 |
| Task opens | 167, of which 115 (69 %) from the Claude screen |
| Writes | capture 134, reply 118, mark seen 38, new chats 33, archive 24, edits 12, ticket answers 8, done 1, undo 1 |
| Taps in two days | 248: Send 46, new task 30, capture's Claude button 23, capture's Add button 4 |
| Swipes, long presses, drags in two days | 0 |
| Fields never edited from the app | due, repeat, list, tags, hide-until, estimate |
| Slow requests | 150: `/api/tasks/{id}/activity` 702 ms on average, capture 460 ms (worst 13 s) |
| Live state on 2026-11-18 | 23 need you, 128 finished (about 104 unread), 5 running, 60 questions; Tasks 62; Ready 52; Blocked 8 |

The usage doc's own summary holds: "The app is a Claude console first, a chore list a distant second."
The design should spend its care on three things, in this order: reading what Claude did, answering
Claude, and adding. Chores should cost nothing to keep. Everything else has to be reachable and
consistent, and need not be close.

### 1.2 Navigation has been rearranged five times in six days

| Date | Phone bar | Commit |
|---|---|---|
| 11-13 | Today, Claude, +, Everything, Search | the v3 design |
| 11-15 | a Chat slot added "for the thumb" (todo thnd) | `cbed2a8ac5d3` |
| 11-16 | Today, Claude, + (Chats becomes a Claude segment) | `bfac841802aa`, `4cee2909ef1a` |
| 11-16 | Today, Tasks, Claude, + (Everything renamed Tasks, todo t43d) | `0c955210c8e7` |
| 11-18 | Today, Tasks, Claude, Chats, + (todo cbzw) | `da935d2bb50b` |

Each line-up answered a real request. The churn comes from navigation being code. `TABS` in
`web2/src/components/Nav.tsx:58` is a fixed list, and the bar (`:111`), the rail (`:130`), the sidebar
(`:191`), the phone menu and the `G` chords (`web2/src/keymap.ts:25`) are each edited by hand to match it.
What that leaves behind:

- The phone's `⋯` menu has eleven items (`web2/src/screens/ScreenHeader.tsx:21`): Chat with Claude,
  Search, Calendar, Tasks, Ready, Blocked, History, Settings, Gestures, Refresh, Commands. Eight are
  destinations (two of them already on the bar), two are tools and one is help. See
  `docs/design-v2/phone-menu-phone.png`.
- The sidebar has eight fixed links, then "Views", "Lists" and "Tags". One fixed link, "Recently added",
  is `#/all?recent=1` (`Nav.tsx:208`): a hidden switch on another screen, not a filter and a sort.
- Chats is a top-level entry whose address is a Claude segment (`CHATS_HREF`, `Nav.tsx:54`), and there is
  a second chat screen at `#/chat`.
- The Claude segment is kept in the address (`seg=`) and also in `localStorage`
  (`magictodo:claude-seg`, `web2/src/screens/Claude.tsx:207`), so the same link can open two ways.
- The week and month grids are a destination (Calendar, `#/cal`, whose tab label is "Week") and also a
  List, Week, Month switch on Tasks.

### 1.3 Thirteen row components, and one waiting task drawn three ways

| Component | Where | Draws |
|---|---|---|
| `TaskRow` | `components/TaskRow.tsx:74` | a task on Today, Tasks, Ready, Blocked, Search |
| `RunningCard`, `WaitingCard`, `QueuedRow`, `FinishedRow` | `screens/Claude.tsx:53`, `:98`, `:128`, `:148` | a Claude task, one component per state |
| `ChatRows` | `screens/Chat.tsx:31` | a chat |
| `AskRow`, `TicketRow` | `components/Pebble.tsx:160`, `:249` | a question, a ticket |
| History `Row` | `screens/History.tsx:46` | a change |
| `JobRow` | `components/Jobs.tsx` | a scheduled job (opens `JobPane`, MTD-7i2hc4) |
| `Chip`, `ProjectedRow`, `DoneRow`, `Title` | `screens/CalendarWide.tsx:24`, `Calendar.tsx:96`, `:106`, `CalendarMonth.tsx:93` | a task on a calendar |

A task that waits on Alex is a `TaskRow` with a "Needs you" pill on Today and on Tasks, a `WaitingCard`
with its own answer box on Claude, and a "Claude needs you" card on its own page. Measured on the live app
at 412x915: the Claude screen
spends about 300 px on its header and usage card before the segments; a waiting card is about 200 px and
a finished row about 140 px; so the first screen shows two waiting cards and 23 of them are about
4,600 px of scrolling. `docs/design-v2/claude-phone.png` shows the same layout on seeded data. The states
also disagree about gestures: a swipe is Done and "Not today" on a task row (`TaskRow.tsx:92`), read and
archive on a finished row (`Claude.tsx:160`), and nothing on the other eleven.

### 1.4 Views are code, and some are defined three times

- "Ready" is defined in `magictodo/views.py:95`, in `web2/src/lib/query.ts:316` and in
  `web2/src/data/selectors.ts:195`. "Blocked" likewise: `views.py:104` and `:110`, the query context, and
  `selectors.ts:208`.
- Today's sections (`todayGroups`, `selectors.ts:87`), the Claude groups (`claudeGroups`, `:310`) and
  "Recently added" (`:141`) are functions with their limits written in (`IMPORTANT_MAX = 5`,
  `UNDATED_MAX = 5`, `JUST_ADDED_HOURS = 24`).
- Meanwhile the app already has the general mechanism: a filter language with a Python twin and shared
  test cases (`query.ts`, `magictodo/query.py`, `tests/cases/query.json`) and saved views with a query, a
  layout and a sort (`magictodo/savedviews.py`). Only Alex's own views use it. The built-in screens do not.
- View state lives in four places: the address (`q`, `seg`, `recent`, `v`, `d`), `localStorage`
  (`mtd.sort.*`, `magictodo:claude-seg`, `magictodo.history-all`), the saved view, and component state.
  A reload or a shared link does not always show the same thing.

### 1.5 Eight inputs that find, and one reply box mounted six ways

Inputs that find or pick, each with its own matching rules: the filter box (`components/FilterBar.tsx:185`),
the filter sheet's box (`:273`), "Search everything" (`screens/Search.tsx:143`), the palette
(`components/CommandPalette.tsx:126`), "Search chats" (`screens/Chat.tsx:98`), "Move to…"
(`components/Editors.tsx:441`), "Waits for…" (`:541`) and the project picker
(`components/ProjectPicker.tsx:55`). The `/` key means "Search everything" in one table
(`keymap.ts:17`) and "filter, or search" in another (`:94`), and what it does depends on the screen
(`web2/src/keyboard.ts:117`). The palette does not search notes; the Search screen does
(`docs/find-filter-sort.md`, "left for later").

The box that writes to Claude is one component (`components/ReplyBox.tsx`) mounted six ways with six
wordings: "Answer, and Claude picks it back up…" (`Claude.tsx:116`), "Message Claude…" (`Chat.tsx:203`),
"Tell Claude what to do in <project>…" (`Project.tsx:73`), "Your answer…" (`TaskPage.tsx:806`,
`Pebble.tsx:152`), "Tell Claude…" (`TaskPage.tsx:822`) and "Ask a follow-up or give Claude more to do…"
(`docs/design-v2/task-claude-finished-phone.png`). They do three different things (resume a session, queue
a new task, send a chat message) and nothing on screen says which.

### 1.6 Verbs change with the surface

- `D R L T A F2` open the task page first and edit there (`keyboard.ts:41`), so they do nothing for a
  selection of several tasks, while `X S M C P Del` do work on a selection (`:88`).
- `P` cycles blind through normal, Important, Someday (`keyboard.ts:103`). The long-press sheet has two
  toggles instead (`components/RowSheet.tsx:48`), and the palette has two items, with the key shown on one
  (`CommandPalette.tsx:162`).
- The same verb is "Give to Claude" on the chips (`TaskPage.tsx:306`), "Assign to Claude" in the top bar
  (`:236`) and "assign give claude take back" as a palette value (`CommandPalette.tsx:169`).
- Undo is four things: `U` ("this device's newest change", `keymap.ts:46`), `todo undo` ("undo the last
  completion"), `todo revert` (one event by id) and a "Not done after all" button (`TaskPage.tsx:482`).

### 1.7 Three ways to open a thing, and two property editors

A task opens as a full page on the phone (`web2/src/App.tsx:230`), a dialog on a tablet (`:255`), a pane
on the desktop (`:290`) and a second dialog over the desktop's wide calendar (`:296`). A ticket opens in
the desktop pane through `?pt=` and unfolds inside the list everywhere else (`Pebble.tsx:52`). A chat is a
task page drawn by a different component. Properties are chips on the phone and labelled rows on the
desktop, as two implementations (`TaskPage.tsx:265`, `:332`, chosen at `:329`). The page is 903 lines,
and much of it draws one conversation as six separate blocks: a status pill, a "Claude needs you" card, a
now card, a result card, "What you asked" and "Claude's log" (`TaskPage.tsx:575`–`:830`).

### 1.8 Several words per concept

| Concept | Words in use today |
|---|---|
| Put away until a day | "Not today", "Resting", `is:hidden`, `--hide-until`, "Waiting for a date", "Back on the list now", "scheduled", `todo snooze` |
| Claude waits for Alex | "Needs you", "Waiting", "Claude needs you", the `needs-alex` tag |
| A task Claude works on | task, job ("Give Claude a job"), run, session ("Continues the same session") |
| Writing to Claude | Answer, Reply, Tell, Message, Ask a follow-up |
| Handing over | "Give to Claude", "Assign to Claude", "Take back", "take it back" |
| A result not opened | seen (`todo seen`), unread, a lime dot |
| All open tasks | Tasks, Everything (`#/all`, `G E`), "all" |
| The date grids | Calendar (sidebar), Week (tab label), `cal` |
| Where work is filed | list, project, folder, `cwd` |
| Things attached | Attachments, files, artifacts |
| Finding | Search, Filter, Find |

`docs/find-filter-sort.md` already lists "one word for hidden tasks" as left for later. The CLI settled it
long ago: `todo snooze`, `todo unsnooze`, and the help for `todo blocked` says "for a later day (snoozed)".

### 1.9 Chrome before content

On the phone, Tasks spends about 215 px on a header, a chip row of saved views and a filter row before the
first task. The Claude segment bar does not fit: at 412 px it shows "Needs you, Finished, Running" and half
of "Chats", with Questions and System off screen. Headers are strings joined with middle dots ("4 running
· 1 queued · 7 scheduled · 7 runs today"), section labels are uppercase and letter-spaced
(`Nav.tsx:215`, "TIME", "RESULT", "ATTACHMENTS" on the task page), and waiting items are cards. None of
that carries information that a plain line would not.

### 1.10 What is good and stays

The store and its export. The CLI and the parity rule. The filter language and its shared cases. Saved
views. Capture: two send buttons, no modes, the text on screen is the text saved. The reply box widget
itself, with attachments and the Chat button beside Send (todo 8fgc). Chats only on the Chats page (todo
d295), ordered by when Alex last spoke (todo sb03). History with per-event undo and the 8-second Undo
pill instead of toasts. Cache-first loading. The colour tokens, where each signal hue has one meaning.
The key map, almost all of it.

## 2. Principles

Each one can be checked by a test or a `grep`, and the build tickets add those checks.

1. **One list engine.** Every screen that lists things is a view record. Check: no file under
   `web2/src/screens/` filters, groups or sorts tasks; `todo view list` prints every destination in the
   navigation.
2. **One row.** Check: one component draws every item in every list, at every width.
3. **One status, one glyph, one place.** Every item has exactly one status, shown by the leading glyph and
   nowhere else. Check: a table test maps each fixture item to one status; each status has a filter term,
   and its name is the same in the section title, the filter chip and the CLI.
4. **One verb table, object first.** You point at things, then say what to do. Check: the key map, the
   palette, the long-press sheet, the selection bar, the swipes and the CLI help are generated from the
   table or compared with it by a test; every verb works on a selection of several items with no detail open.
5. **One line, and one meaning per term.** Check: one input component finds, goes and picks; a term such
   as `list:house` is covered by the shared cases as a filter, as a capture chip and as a CLI flag.
6. **The address is the state.** Check: reload and Back reproduce the view, the focused section, the find
   text, the sort, the layout and the open item. `localStorage` holds caches, drafts and a named handful
   of device preferences (pane widths, key hints, auto-advance), and no view state.
7. **One word per concept.** Check: a test greps UI strings and CLI help for retired words.
8. **The same design at every width.** Check: the phone bar's entries are the sidebar's first four;
   components do not branch on layout outside three shells (navigation, page or pane, sheet or popover).
9. **Nothing waits and nothing is lost.** Check: with the network cut after the first load, every view and
   every item's detail still paints; a capture typed offline is kept and sent; every verb has an inverse in
   the table, or is marked "cannot be undone".

## 3. The model

### 3.1 Objects

| Object | What it is | Today's names |
|---|---|---|
| **Task** | The one thing Alex or Claude can do. Everything about it is a facet (3.2). | task, subtask, chore, capture, job, run |
| **Chat** | A task that is only a conversation with Claude and stays open. Shown on Chats and nowhere else. | chat |
| **Ticket** | A project's own work item (Pebble). | ticket |
| **Question** | A ticket that asks Alex something. Answering it is a Reply. | Ask Alex ticket, ask |
| **Job** | A registered program that runs on a schedule (`todo job`). The only thing called a job. | job, system job |
| **Change** | One event in the history, with its undo. | event, history row |
| **List** | Where a task is filed. A list may have a folder where Claude works (3.5). | list, project, folder |
| **Tag** | A label. A task has any number. | tag |
| **View** | A saved way of looking: filter, sections, sort, layout. | screen, tab, segment, view, quick filter |

A subtask is a task with a parent, not a separate thing. A task given to Claude is still a task. Four
kinds of item can appear in a list: task (chats included), ticket (questions included), change and job.
They share the row and the detail frame, and differ in which facets they have.

### 3.2 Facets of a task

State (open, done, archived). Who (me, Claude, the housekeeper). Due. Start (the day it comes back;
stored as `hide_until`). Repeat. Priority. List. Tags. Parent. Blocked by. Conversation (Alex's messages,
Claude's messages and Claude's steps, with "unread" and "needs you" derived from it). Files. Estimate and
cost. Folder and model, for Claude's tasks.

Every facet is one filter key, one chip in the detail, one picker and one CLI flag. A facet that is empty
is not drawn.

### 3.3 Status

Status is derived, never stored twice, and the first matching row wins.

| Status | Rule | Glyph | Filter | Tap on the glyph |
|---|---|---|---|---|
| Archived | archived | small box, dim | `is:archived` | opens |
| Needs you | Claude stopped and waits for Alex | spark, amber | `needs:me` | opens, composer ready |
| Running | Claude is working | spark, violet, moving | `is:running` | opens |
| Queued | given to Claude, not started (may have a start day) | spark outline, violet | `is:queued` | opens |
| Failed | Claude's run ended in an error | cross, coral | `is:failed` | opens |
| Stopped | Alex stopped the run | square, grey | `is:stopped` | opens |
| Done | done | check, lime when new and dim after | `is:done` | Not done (Alex's tasks) |
| Blocked | waits on another task | circle with a bar | `is:blocked` | Done |
| Snoozed | start day in the future | dashed circle | `is:snoozed` | Done |
| Open | everything else | circle | `is:open` | Done |

Two rules make the glyph column readable at a glance. A circle is Alex's to tick; a spark is Claude's and
opens the conversation. Shape says the state; colour says whose move it is (amber: yours; violet: Claude's;
coral: something went wrong; lime: finished).

One mark sits on top of a status: **unread**, a dot at the glyph's corner, on a task Claude finished,
failed or stopped that Alex has not opened (`is:unread`). "Finished" means any of Done, Failed and
Stopped for a Claude task (`is:finished`).

Start is one facet with three uses. A task Alex snoozes gets a start day ("back Mon"). A repeating task
that was just done comes back on its due day ("back Dec 9"; today's "Resting"). A task given to Claude
with a start day is Queued and reads "starts Mon". `start:` filters like `due:` does, with one extra
value, `start:due`, for the repeating case.

### 3.4 One word per concept

| Concept | The word | Retired (kept as CLI aliases and in old links) |
|---|---|---|
| Put away until a day | **Snooze**, Snoozed, shown as "back Mon" | Not today, Resting, hidden, hide until, Waiting for a date, Back on the list now |
| Claude waits for Alex | **Needs you** (`needs:me`) | Waiting, Claude needs you, `needs-alex` as a visible tag |
| A ticket asking Alex | **Question** | Ask Alex ticket, ask |
| A result not opened | **Unread**, Mark read | seen (`todo seen` gains the alias `todo read`) |
| Take something out of your lists without changing it | **Hide**, Unhide, the **Hidden** screen (`is:hidden`) | not Snooze (that is "back on a day"), not Archive (that ends it); a hidden Claude task keeps running |
| Hand a task over | **Give to Claude**, Take back | Assign to Claude, take it back |
| What Claude works on | **task** | job, run, session |
| A scheduled program | **Job** | system job |
| Write to Claude on an item | **Reply** | Answer, Tell Claude, Message Claude, Ask a follow-up |
| A live conversation | **Chat** | |
| Priority | **Important, Normal, Someday** | high, low, none (still the stored values) |
| Change where it is filed or nested | **Move** | "Move to a list or under a task", List |
| Change the hand order | **Reorder** | Arrange, Move up or down |
| Things attached | **Files** | Attachments, artifacts |
| All open tasks | **Tasks** | Everything |
| The date grids | **Calendar**, with layouts Week and Month | Week |
| Where work is filed | **List** | project, folder |
| Look for something | **Find**; the terms are a **filter** | Search, Search everything |
| Make a task | **Add** | New task, capture (still the CLI word) |
| Take a change back | **Undo**; each verb's inverse has its own name | revert, Not done after all |

The writing rule from Anthropic's frontend-design skill applies to all of it: an action keeps its name
through the whole flow, so the button says Snooze, the status says Snoozed, the filter is `is:snoozed`,
History says "Snoozed until Mon" and its undo says Unsnooze.

### 3.5 List and project are one concept

Today lists hold chores (house 15 open, housekeeper 8, coffee 6) and folders hold Claude's work (95 of 122
top-level Claude tasks have one). They never overlap, 121 finished Claude tasks sit in no list at all, and
the app has two pickers, two filter keys and two sidebar sections for what Alex thinks of as "where does
this belong".

The call: a task belongs to one list, and a list may have a folder. `house` is a list without a folder. A
list with a folder is what the app calls a project today: Claude works there and its tickets live there.
This starts as a derived facet with no data change (the task's own list, else the project of its folder,
else none, shown as Inbox), so it can be undone by deleting one function. It is the last build step and
has an Ask Alex entry (7.4), because it changes what the sidebar's Lists section holds.

#### The folder tree (todo 84aj, 2026-11-27)

With every folder a list, the sidebar's Lists held some fifty flat rows, and tasks in folders with no
project of their own (house/lawn) piled up in the `life` list. Lists is now the tree those folders form in
life/: area > subfolder > project, with nested projects under their parent. The model is
`web2/src/data/foldertree.ts`; the sidebar and Browse draw it with `components/ListTree.tsx`; the Projects
screen draws its rows through the same model (`folderTree`).

- **Plain lists first, then the tree.** Inbox and the lists with no folder (coffee, housekeeper, review)
  stay plain rows above it. A plain list named like an area merges into that area's node: the `house`
  chores list and life/house are one node, and its query covers both (`list:house,life/house`). That is
  the only merge. A plain list can't share a name with a project, because a project's key is its list.
- **Where a task sits.** A task in a project's folder belongs to that project's node. A task in a folder
  under life/ with no project sits at its area/subfolder ("house/lawn", the label rows already use), not
  in `life`. A project outside life/ is a top-level node of its own. Only something directly in life/
  shows a "Life" node.
- **Counts roll up.** A node's count covers the open top-level tasks in it and below it, the same tasks
  the old sidebar counted. A node with no tasks but chats shows the chat count with a bubble and opens
  its chats (`is:chat`). A node with only open tickets shows no number and opens its project's tickets on
  the Claude screen.
- **Clicking a node shows its subtree.** A leaf project keeps `list:<key>`. Any other node uses its
  folder, `list:life/<area>/<sub>`. A `list:`/`project:` value with a slash is a folder, and it now
  matches the folder's whole subtree: tasks whose folder is in it, and tasks whose list is a project
  inside it (`folderIn` in lib/query.ts, `folder_in` in magictodo/query.py, kept identical).
- **What shows.** Only nodes whose subtree has open tasks, chats or tickets show. "Show empty folders"
  at the end of Lists (per device) shows every project. Below the areas, a run of folders that hold
  nothing but one child folds into one row ("medical-records/xray"). Areas always keep their own row,
  so the top level reads like life/.
- **Folding.** Each node folds with its chevron, remembered on this device (`mtd.pref.tree.side`). The
  node on screen and the nodes above it are always open. Sorted by name.
- **Projects screen.** The same shape: an area is a fold header with its summary ("17 projects, 2
  running, 22 queued, 9 tickets left"). A project with projects inside it is a row with theirs indented
  below it. A folder with no project is a sub-line ("wear/"). Areas with something running or queued
  start open, and a filter opens everything. Fold state is stored separately (`mtd.pref.tree.projects`).
  Within an area, rows keep the chosen sort.
- **Phone.** Browse's Lists is the same tree with 44 px rows and its own chevrons. Typing in Browse
  flattens it and labels each node with its full path. On Projects the area name keeps its width and
  the summary truncates.
- **New folders show up by themselves.** Nothing is stored. The tree is drawn from the tasks and the
  project registry (GET /api/pebble), so a topic folder a chat creates (todo pq1p) appears as soon as it
  has a `.pebble` or a chat working in it.

## 4. The design

### 4.1 Views: the list engine

A view is a record. This is the Claude view:

```
name      Claude                    shown in the navigation
slug      claude                    its address, #/claude
key       c                         the chord g c
filter    who:claude                every section is narrowed by it
sections  Needs you   needs:me                  cap 7
          Unread      is:unread                 cap 5
          Questions   kind:ticket is:question   cap 3
          Running     is:running
          Queued      is:queued                 cap 3
          Finished    is:finished               cap 5
sort      newest first
layout    list                      or week, or month
header    usage                     one optional element above the list
badge     Needs you                 the section counted on the pin
pinned    yes, position 3
```

The rules of the engine:

1. **Built-in views and Alex's saved views are the same kind of record**, in the same table
   (`saved_views`), printed by `todo view list`. A built-in can be edited and has a Reset.
2. **Sections are tried in order and an item appears in the first one it matches.** A section may have a
   cap. "Show all 23" focuses the section: the same view with `?section=needs` in the address, uncapped,
   and Back returns to the overview. This is what a Claude segment is today and what Today's "No date,
   5 of 12" already wants to be.
3. **`group` is shorthand** for one section per value of a facet (list, status, due, who, priority, tag,
   day), in the facet's own order. A grouped view narrowed to one value falls back to grouping by status.
4. **Nothing is listed twice.** When an ancestor is in the same section, the item shows under it. When
   not, a subtask shows alone with its parent's title as context. (`todayGroups` does this today.)
5. **Typing a filter narrows the view.** Terms are ANDed with the view's filter, as
   `docs/find-filter-sort.md` decided. Widening to everything is an explicit step (4.6).
6. **The address holds what was chosen on the spot**: find text, sort, group, layout, section. "Save"
   writes them into the view, or into a new one. Nothing about a view is kept per device.
7. **One count line, in the same place in every view**, made from the sections: "23 need you, 104 unread,
   5 running". A view may have one header element above the list (Today's week strip, Claude's usage line).
8. **An empty section is not drawn.** An empty view says what would put something in it and offers the
   one action that does.
9. **Layouts draw the same items another way**: list, week, month. The calendar chip is the row with only
   its glyph and title.

The built-in views, written as data. The queries state the intent; each port ticket pins the exact
query with a test that compares the old function and the new record on the same data.

| View | Address | Filter | Sections (cap) or grouping | Sort |
|---|---|---|---|---|
| Today | `#/today` | open | Just added `who:me created:<1d` (5); Important `who:me p:high` (5); Overdue `who:me due:overdue`; Due today `who:me due:today`; Upkeep `#upkeep due:overdue,today` (one line); Housekeeper `who:housekeeper due:overdue,today`; Next up `who:me due:+1d..+7d start:none,due`; No date `who:me due:none is:top` (5) | due |
| Tasks | `#/tasks`, alias `#/all` | `is:active` | group: list | hand order |
| Calendar | `#/calendar`, alias `#/cal` | open, and done on its day | group: day; layout week or month | due |
| Claude | `#/claude` | `who:claude` | as above | newest |
| Chats | `#/chats`, aliases `#/chat`, `#/claude?seg=chats` | `is:chat` | none | last said |
| Ready | `#/ready` | `is:ready` | group: list | hand order |
| Blocked | `#/blocked` | open | Blocked `is:blocked`; Snoozed `is:snoozed` | back soonest |
| Recently added | `#/recent`, alias `#/all?recent=1` | `created:<14d` | none | newest added |
| History | `#/history` | `kind:change` | group: day | newest |
| A list or a tag | `#/tasks?q=list:house`, as today | Tasks, narrowed | group: status | hand order |

New filter terms, each added to both parsers with shared cases: `needs:me` (also `needs:phone`,
`needs:watch`, from the tags of those names); `is:unread`, `is:running`, `is:queued`, `is:failed`,
`is:stopped`, `is:finished`, `is:chat`, `is:snoozed` (with `is:hidden` kept as an alias); `start:` (dates
as for `due:`, a start day that has passed counts as none, and `start:due` means "back on its due day");
`kind:task|ticket|change|job` (task unless said); `by:me|claude` for changes. A section whose query names
another kind stands apart from the view's task filter.

What this removes: `todayGroups`, `recentlyAdded`, `readyRows`, `blockedGroups`, `claudeGroups` and their
`views.py` twins become records plus one evaluator on each side, `Ready.tsx`, `Blocked.tsx`,
`Project.tsx` and `Search.tsx` become records, and the limits written into `selectors.ts` become caps
Alex can change.

### 4.2 Navigation: pins

There are two kinds of destination: views, and two pages (System, Settings). The navigation is the list
of pinned views, in Alex's order.

```
phone, the Claude view                         phone, Browse (the line, empty)
┌────────────────────────────────────────┐     ┌────────────────────────────────────────┐
│ Claude ▾                    find    ⋯  │     │ Find or go to…                         │
│ 23 need you, 104 unread, 5 running     │     │                                        │
│ 48 % of the week used, on pace       ▸ │     │ 1  Today                  5            │
│                                        │     │ 2  Tasks                 62            │
│ Needs you 23                  Show all │     │ 3  Claude                23            │
│ ✦ Plan the Thanksgiving grocery     2m │     │ 4  Chats                               │
│   order                                │     │ ────────── on the bar above ────────── │
│   Is it 6 or 8 people this year, an…   │     │ 5  Calendar                            │
│ ✦ Compare the three roof quotes    Sat │     │ 6  Ready                 52            │
│   Two quotes leave out the gutters…    │     │ 7  Blocked                8            │
│   (five more rows)                     │     │ 8  Recently added                      │
│ Unread 104               Mark all read │     │ 9  History                             │
│ ✓ Research violin cases under $200  1h │     │ Views   This week, Upkeep ahead        │
│   Short version: get the Bobelock…     │     │ Lists   house 15, housekeeper 8, coffee 6│
│ (Questions, Running, Queued, Finished) │     │ Tags    #fun, #upkeep                  │
├────────────────────────────────────────┤     │ System                Settings         │
│ Today 5   Tasks   Claude 23  Chats (+) │     └────────────────────────────────────────┘
└────────────────────────────────────────┘
```

- **The phone bar is the first four pins and the add button.** The rail shows the pins as icons. The
  sidebar shows every pin, then lists, then tags: it is Browse, left open.
- **Seeded exactly as today**: Today, Tasks, Claude, Chats on the bar, then Calendar, Ready, Blocked,
  Recently added, History. The day this ships, nothing moves.
- **Reordering is a drag in Browse** (or `todo view pin Claude --position 2`). The bar, the rail, the
  sidebar and the chords follow, because all four read the same list. The next change of habit costs a
  drag instead of a commit and a rebuild.
- **Browse is the line with nothing typed** (4.6): pins, views, lists and tags, narrowed as Alex types.
  It opens from the view's title, from the find button and by pulling the list down. It replaces the eight
  destinations of the phone's `⋯` menu.
- **The `⋯` button holds only the open view's options**: Sort, Group, Layout, Save view, Select, Refresh.
  Gestures and the key list move to one help sheet (`?`, and a row in Settings). Commands is the line's
  Do mode. "Chat with Claude" is the Chats pin and the Chat button on every item.
- **A pin shows its view's badge**: the count of the section the view names (Today: Overdue and Due
  today; Claude: Needs you), and a dot when it has unread items. Questions do not count, as v3 decided.
- **Chords**: `g` then a view's letter, as today, or `g 1` to `g 9` by position. After `g`, a small list
  of the letters appears.

At 412x915 the wireframe's first screen holds seven Needs you rows and the Unread header. Today it holds
two waiting cards.

### 4.3 The row

```
phone                                          desktop
┌────────────────────────────────────────┐     ○  Clean toilets   house  ↻ 3 wk                3d late
│ ○  Clean toilets               3d late │     ◌  Change the furnace filter   house  ↻ 3 mo  back Dec 9
│    house  ↻ 3 wk                       │     ✦  Plan the Thanksgiving grocery order               2m
│ ✦  Plan the Thanksgiving grocery    2m │        Is it 6 or 8 people this year, and does anyone need…
│    order                               │     ✧  Research standing desks            $0.41  starts Mon
│    Is it 6 or 8 people this year, an…  │
└────────────────────────────────────────┘
```

Slots, always in this order: glyph, priority mark, title, second line, when.

- **Glyph**: the status (3.3), with a 44 px target. It is the only place a status is drawn. No pills.
- **Title**: two lines at most on the phone, one on the desktop. Important is a `!` before the title;
  Someday dims the title.
- **Second line**: one of two things. For Needs you, Unread and chats, the start of the last message. For
  a Running task, the step Claude is on. Otherwise the meta, in a fixed order: list, repeat, subtasks done
  of total, tags, files, estimate or cost. Each has its own slot and mark; nothing is joined with dots. On
  the desktop the meta sits on the title's line.
- **When**: right-aligned, one value. A due day (coral when late, amber today), "back Mon", "starts Mon",
  the time running, or how long ago the last message came.
- **No inputs and no cards.** A row is a line in a list. Rows with subtasks keep the disclosure chevron.
- **Tap** opens. **Tap on a circle** is Done. **Long press** selects the row and shows its verbs.
  **Swipe right** is the status's main verb (Done; Mark read). **Swipe left** puts it away (Snooze when
  open, Archive when finished). One sentence covers every row.

Tickets, questions, changes and jobs use the same slots: a question is a spark-coloured `?` glyph, the
question as the second line and its age as the when; a change is its verb's glyph, what changed, and when,
with Undo as its swipe and its button.

### 4.4 The detail

```
┌──────────────────────────────────────────────┐
│ ←  Claude, Needs you, 3 of 23        ↑  ↓  ⋯ │  where you came from, position, previous and next
│ ✦  Plan the Thanksgiving grocery order       │  glyph and title (tap the title to rename)
│ needs you   Home   due Thu   #food   +       │  one line of property chips
│                                              │
│ Notes       (shown when there are any)       │
│ Subtasks    2 of 5                           │
│                                              │
│   you       Plan the order. Budget $300.     │  the conversation, in time order
│   ▸ 5 steps, 1 file, $0.41, 7 min            │  Claude's work, folded
│   Claude    The menu is drafted (menu.md).   │
│             Is it 6 or 8 people this year,   │
│             and does anyone need gluten-free?│
│                                              │
│ Files       menu.md                          │
│ History     ▸                                │
├──────────────────────────────────────────────┤
│ Reply to Claude…                 Chat   Send │  the one composer; camera, voice, file
└──────────────────────────────────────────────┘
```

1. **One frame for every kind of item.** The parts come in a fixed order and each is drawn only when it
   has content: header, property chips, notes, subtasks, conversation, files, history. One composer is
   pinned at the bottom.
2. **Properties are one line of chips at every width.** A chip shows a facet's value; tapping it opens
   that facet's picker, the same one its key opens. Empty facets sit behind one `+` chip. This replaces
   the phone chips and the desktop rows with one implementation.
3. **The conversation is one transcript**: what Alex asked, Claude's steps folded into one line for each
   stretch of work (open while running, showing the current step), Claude's result or question, Alex's
   replies. It opens at the start of Claude's last message. This finishes "a job is a conversation"
   (approved, MTD-r3akfq): a chat and a Claude task become the same page, and the status pill, the
   "Claude needs you" card, the now card, the result card, "What you asked" and "Claude's log" become
   messages in it.
4. **The composer is the one place to write to Claude about an item.** Its placeholder says what sending
   does: "Reply to Claude…" (Needs you: Claude picks the task back up), "Ask a follow-up…" (finished:
   continues the same work), "Tell Claude to do this…" (a task of Alex's: gives it to Claude with the
   note), "Message…" (a chat), "Answer…" (a question). Send is Enter. The Chat button beside Send stays on
   every one (todo 8fgc) and opens a chat about the item with what was typed.
5. **A page under 1200 px, a pane beside the list from 1200 px** (today's desktop threshold,
   `web2/src/lib/media.ts:8`). No dialogs. Tickets, questions and jobs open in the same frame.
6. **The header says where you are**: "Claude, Needs you, 3 of 23", with previous and next.
7. **Advance.** When a verb takes the item out of the section it was opened from (Reply to a Needs you
   item, Done, Snooze, Archive, Mark read), the next item of that section opens. Otherwise the item stays.
   One device preference turns advance into "back to the list".
8. **It paints from the cache at once.** Older steps of the conversation load afterwards
   (`/api/tasks/{id}/activity` averages 702 ms today and must not hold the page).

### 4.5 Verbs

One table. The CLI column lists today's commands; exact flags are in `todo <command> --help`.

| Verb | Works on | Value | Key | CLI | Inverse |
|---|---|---|---|---|---|
| Open | any item | | `Enter`, `e` | `todo show` | `Esc` |
| Done | a task | | `x` | `todo done` | Not done (`todo undo`) |
| Snooze… | a task | a day; tomorrow when none is given | `s` | `todo snooze` | Unsnooze (`todo unsnooze`) |
| Archive | a task, a chat | | `Del` | `todo archive` | Unarchive (`todo unarchive`) |
| Mark read | a finished Claude task | | `Shift+I` | `todo seen` | Mark unread (`Shift+U`) |
| Due… | a task | a day, and the repeat | `d` | `todo edit --due` | the old value |
| Repeat… | a task | an interval | `Shift+R` | `todo edit --every` | the old value |
| Priority… | a task | 1 Important, 2 Normal, 3 Someday | `p` | `todo edit --priority` | the old value |
| Move… | a task | a list, or a task to go under | `m` (`l` shows lists only) | `todo move`, `todo edit --list` | the old place |
| Tags… | a task | tags | `t` | `todo edit --tag`, `--untag` | the old tags |
| Blocked by… | a task | a task | `b` | `todo block` | Unblock (`todo unblock`) |
| Give to Claude | a task | a folder, optional | `c` | `todo edit --assign` | Take back (`c`) |
| Reply | a Claude task, a question, a chat | text | `r` | `todo reply`, `todo ticket answer` | none: it cannot be unsent |
| Chat about this | any item | text | `Shift+C` | `todo chat --about` | Archive the chat |
| Stop | a running task | | the line | `todo stop` | Run again |
| Run again | a finished task | | the line | `todo again` | Stop |
| Add subtask | a task | text | `a` | `todo add --parent` | Archive |
| Rename | a task | text | `F2` | `todo edit` | the old title |
| Reorder | a task | up, down, in, out | `mod+arrows`, drag | `todo move` | the old place |
| Add | | text | `n` | `todo capture` | Archive |
| Undo | the newest change | | `u`, `mod+Z` | `todo undo`, `todo revert` | |

1. **Object first.** Focus a row or select several, then give the verb. A verb with a value asks for it
   in the line (4.6), with the verb shown as a chip. No verb needs the detail open, and every verb takes a
   selection of any size.
2. **Everything that names a verb reads this table**: the key map and the `?` sheet, the line's Do mode,
   the long-press sheet, the selection bar, the hover buttons, the swipes, the CLI help, History's lines
   and their undo buttons, and the prompt given to `todo-nl`. A test compares them, so a verb cannot have
   two names again.
3. **Every verb names its inverse.** Undo runs the inverse of the newest change. A change in History has a
   button named by its inverse ("Unsnooze"). Reply and Chat about this cannot be unsent; the table says
   so and they show no Undo pill. Give to Claude has an inverse, and its pill says "Take back" instead of
   "Undo", because taking a task back does not undo what Claude has already done.
4. **`.` repeats the last verb with its value** on whatever is selected now. `d fri Enter` on one task,
   then `j .` on the next.
5. **Pickers are short and take digits.** `p` opens three choices, and `1`, `2` or `3` picks one. This
   replaces the blind cycle and works on a selection whose tasks differ.

### 4.6 The line: find, go, do, pick

One input component, in one place (the top of the list on the desktop, above the keyboard on the phone),
with its mode shown as a chip at its left. It replaces the filter box, the filter sheet's box, the Search
screen, chat search, the palette, "Move to…", "Waits for…" and the project picker.

```
find, in Tasks                                         do, with three rows selected
┌──────────────────────────────────────────────────┐   ┌──────────────────────────────────────────────┐
│ Find  list:house  toil▏                  2 of 62 │   │ Do  3 selected  Due…  fri▏                   │
│ Go to  house (list)                              │   │   Fri Nov 20                           Enter │
│ ○  Clean toilets   house  ↻ 3 wk         3d late │   │   Fri Nov 27                                 │
│ ○  Buy toilet brush refills   house       Dec 2  │   │   Repeat…                                Tab │
│ Everywhere: 4 more (done, archived, tickets) Tab │   └──────────────────────────────────────────────┘
└──────────────────────────────────────────────────┘
```

- **Find** (`/`, the find button, or a pull down). The view itself narrows as Alex types: words match
  loosely, `key:value` terms become chips, and the count reads "2 of 62". The arrows move through the
  results without leaving the input, and Enter opens the focused one. The last row widens to everywhere
  (done and archived tasks, notes, tickets); Tab does the same. The text lives in the address, so Back and
  reload keep it.
- **Go** is not a mode. Views, lists and tags whose names match are the first results, so `rea Enter`
  opens Ready. With nothing typed, the results are Browse (4.2).
- **Do** (`mod+K`, or `>` typed first). The verbs for the selection, each with its key beside it, then
  the commands that need no object (Save view, Pause all jobs, Settings). Choosing a verb that takes a
  value turns it into a chip and the line asks for the value.
- **Pick.** `d`, `m`, `t`, `p`, `b`, `s` open the line already holding the verb's chip. So "Move to…",
  "Waits for…", the project picker, the date picker and the tag picker are one component with one way of
  matching. On the phone it is a sheet with the same rows, and tapping a property chip opens it.
- **Add** (`n`, the `+` button) is the same input with the Add chip and two send buttons (4.7).
- **Text is never thrown away.** If a find matches nothing, the empty state offers "Add as a task" with
  the text. Enter never adds by itself from Find, and never searches from Add: the chip says which mode
  the line is in.

Why one line: the eight inputs differ today in where they look, how they match and what Enter does. With
one component, a thing learned once (a term, a key, loose matching, Tab to widen) works everywhere.

### 4.7 Capture

The Add sheet keeps the shape v3 gave it: the text, a row of chips, two send buttons (Add and Claude) and
the attach buttons. There are still no modes: the open view never chooses the button, and the text on
screen is the text saved.

- **New: the view's filing terms come along as chips.** Adding from `list:house` starts with a `house`
  chip; from a tag, the tag; from inside a task, "under <task>". Only terms that can be set on a task are
  carried (list, tag, priority, one due day, parent). `who:` never is. One tap removes a chip. A term
  means the same thing everywhere: a test when filtering, a value when adding, a picker row, a CLI flag.
- **Proposed, and Alex's call (7.2): typed terms.** In the app's Add box only, the explicit terms of the
  filter language (`#tag`, `list:house`, `due:fri`, `p:high`, `every:3w`) would be recognised as they are
  typed, highlighted in place and shown as chips before sending. Nothing is guessed: "tomorrow" in a
  sentence is not a date, and Claude is not involved. Text from voice, the watch and the Keep note is
  never parsed. The capture record keeps the raw text in every case.

### 4.8 Claude's work

The mechanisms above, read as the Claude console the app mostly is:

- **The Claude view** is the record in 4.1. The segment bar that does not fit the phone is gone; every
  count is in the count line; "Show all" opens one section the way a segment does now.
- **Answering** is triage: open the first Needs you row, read Claude's question with its context, reply,
  and the next one opens. The header counts down, "3 of 23". Suggested replies stay above the composer.
- **Reading results**: the Unread section. Opening an item marks it read; a swipe right or `Shift+I`
  marks it read without opening; "Mark all read" on the section header clears the pile in one undoable step.
- **Chats** are their own view and appear nowhere else (todo d295), ordered by when Alex last spoke
  (todo sb03). The view is the list with a composer docked at the bottom; typing there starts a chat,
  with its options (about an item, a list, incognito) as chips. `#/chat` and the old segment link open it.
- **Questions** are a section of the Claude view. A question opens in the detail frame with "Answer…" in
  the composer. They do not count in the badge.
- **A list with a folder** (a project) is the Claude view narrowed to it, `#/claude?q=list:<name>`, with
  its tickets as a section. Today's project links redirect there.
- **Jobs**, the scheduled programs, are `kind:job` rows on the System page: the glyph is the job's
  health, the second line its schedule and last result, the when its next run. They open in the detail
  frame, with their activity as the conversation. "Pause all jobs" is a command in the line.
- **Usage** is the Claude view's header element: one line, "48 % of the week used, on pace", which opens
  to today's card and stays the way Alex last left it.
- **Cost and time** sit in the row's meta slot and in the folded work line of the transcript.
- **"Give Claude a job"** at the foot of the screen becomes the view's add action, "Add a task for
  Claude", which opens the Add sheet.

### 4.9 Phone and desktop

One design, three shells. The breakpoints are today's (`web2/src/lib/media.ts:8`).

| | Under 768 px | 768 to 1199 px | 1200 px and up |
|---|---|---|---|
| Navigation | bar: four pins and Add | rail: pins as icons | sidebar: pins, lists, tags |
| Browse | the line, from the title, the find button or a pull down | the line, from the rail | the sidebar |
| Detail | page | page | pane beside the list |
| The line and pickers | sheet above the keyboard | popover | popover |
| Row | title up to two lines, meta below | the same | title on one line, meta beside it |
| Verbs | chips and the `⋯` sheet in the detail, long-press sheet, selection bar, swipes | both sets | keys, the line, hover buttons |

Two calls behind the table. First, on the phone every verb must be reachable by plain taps from the
detail, because two days of use show 248 taps and no swipe, long press or drag. Gestures stay, as
shortcuts, and all follow the one rule in 4.3. Second, the desktop is where the keyboard grammar pays off,
and it gets no features the phone lacks: the same verbs, reached faster.

### 4.10 Keyboard map

| Key | Does | Against today |
|---|---|---|
| `j` `k`, arrows | next, previous item | same |
| `{` `}` | previous, next section | new |
| `Enter`, `e` | open | same |
| `Esc` | close one level: the line, then the selection, then the detail | the line added |
| `/` | find in this view; `Tab` widens to everywhere | was the filter box on some screens and the Search screen on others |
| `mod+K`, `>` | do: verbs for the selection, then commands | was the palette |
| `?` | keys and gestures | same |
| `g` then a letter | go to a view: `t` Today, `e` Tasks, `c` Claude, `m` Chats, `r` Ready, `b` Blocked, `h` History, `s` Settings | same letters, now read from the views; a hint list appears after `g` |
| `g 1` to `g 9` | go to a pin by its position | new |
| `g p`, `g o` | up to the parent, out to the root task | same |
| `x` | Done | same |
| `s` | Snooze… | was "Not today…" |
| `Del` | Archive | same |
| `c` | Give to Claude, Take back | same |
| `r` | Reply | was Repeat, which has never been edited from the app |
| `Shift+R` | Repeat… (also inside Due…) | new key |
| `Shift+C` | Chat about this | new |
| `Shift+I`, `Shift+U` | Mark read, Mark unread | new |
| `d` `t` `a` `F2` | Due…, Tags…, Add subtask, Rename | no longer open the detail first; work on a selection |
| `p` | Priority…, then `1` `2` `3` | was a blind cycle |
| `m`, `l` | Move… (`l` shows lists only) | `l` no longer opens the detail |
| `b` | Blocked by… | new key |
| `.` | repeat the last verb with its value | new |
| `n` | Add | same |
| `u`, `mod+Z` | Undo | same |
| `v` | this view's options: sort, group, layout, save, pin | new |
| `Space`, `Shift+J` `Shift+K`, `mod+A`, clicks | select | same |
| `mod+arrows`, drag | reorder, nest, un-nest | same |

In any input: `Enter` is the first button and `mod+Enter` the second (Add and Claude; Send and Chat), `Esc`
leaves, and the arrows move through the results.

### 4.11 Undo, speed, motion, look

- **Undo** has three layers and all read the verb table: the 8-second pill after a change, `u` for the
  newest change, and History. History is a view over changes, so it gains find, a `by:` chip in place of
  the "Show Claude's changes too" switch, and a button on each row named by the inverse. Nothing that
  worked gets a toast (v3).
- **Speed.** The first paint comes from the cache. A view is evaluated in the app from the cached items,
  so changing view, section, sort or find text never waits for the network. Writes show at once and are
  queued when offline (the reply box already has this for queued writes, `ReplyBox.tsx`, `offlineOk`).
- **Motion** only answers an action: a row leaving after Done or Reply, the next item arriving on advance,
  a section opening. A running spark moves because the work is live. Nothing animates on load, and reduced
  motion is respected.
- **Look.** The tokens in `web2/src/index.css` stay: the black canvas, the type, five signal hues with
  one meaning each. What changes is where they are used. Section headers are sentence case with the count
  beside them, not uppercase and letter-spaced. Count lines use commas and rows use fixed slots, not
  strings joined with dots. List items are lines, not cards. Colour appears in the glyph column, the when
  slot and the one primary button, and nowhere else. Mono is for ids, keys and code.
- Near-black with one acid accent is a look the frontend-design skill names as a default. It stays
  anyway: it is established, each hue has one job, and a new palette would make nothing more consistent.
  The skill's advice to spend boldness in one place is followed in the glyph column, which is the one
  thing a glance at any screen should read first.

### 4.12 What is taken from where

| Source | Taken | Left |
|---|---|---|
| Linear | A view is a filter plus display options, saved and pinned in the sidebar. The leading status icon. `g` chords. Pickers that take digits. | Teams and workspaces. A palette separate from find. |
| Things 3 | The calm row with a single "when". One date picker that also holds repeat. Pull down to find, type to go. | Built-in lists that are fixed in code. |
| Superhuman | Triage that moves to the next item after each action. A command list that shows each key, so using it teaches the keyboard. Speed as a requirement. | Split inbox tabs. |
| Raycast | One box. An action list for the thing selected. `Enter` for the main action, `mod+Enter` for the second. | Extensions. |
| Todoist | A view made of several queries, one section each. Terms highlighted as they are typed in quick add. | Guessing dates from ordinary words, which would break "saved as typed". |
| OmniFocus | Perspectives as the unit of navigation, built-in and custom alike. A tab bar the user fills. Availability as a status, and a defer date. | Per-perspective settings by the dozen. Review mode. |
| tasks.org | Repeat counted from completion, and a start day that can be "on its due day" (both already here). A drawer where lists, filters and tags are one kind of destination. Colour carried by the checkbox. | Its settings depth. |
| Notion | One store with many views, the layout being a property of the view. A new row takes on the view's filter. | Property-heavy table rows. |
| vim, kakoune | Select first, then the verb, then its value (kakoune's order). `.` repeats. The mode is always shown. A hint list after a prefix key. | Modal text editing, counts, a normal mode to remember. |
| fzf | One loosely matching line. Results narrow as you type. The arrows move without leaving the input. The preview follows the cursor (the desktop pane follows the focused row). | |
| Anthropic's frontend-design skill | Writing: name things as the user thinks of them, not as the system is built, so "session", "run", "cwd" and "segment" leave the screen; an action keeps its name through the flow; empty and failed states say what to do; sentence case; each element does one job. Restraint: structure must carry information; boldness in one place; motion as an answer to an action; visible focus and reduced motion as a floor. | A new palette or typeface: the brief here is consistency, and these are settled. |

## 5. What changes from today

### 5.1 Keep

The store, the CLI, the API and the parity rule. The filter language and saved views (they become the
core). Capture's shape and its "as typed" rule. Chats' rules. History and the Undo pill. The reply box
widget, attachments and the Chat button. The tokens. Almost every key. Every address.

### 5.2 Merge, rename, rebuild

| Today | After | What leaves the screen |
|---|---|---|
| Ten screens with their own list code | view records and one engine | nothing |
| Claude's six segments | Needs you, Finished, Running and Questions: sections of the Claude view. Chats: its own view. System: its own page. `seg=` links open the matching one | the segment bar |
| The Chats segment and the `#/chat` screen | the Chats view with a docked composer | nothing |
| The Project page | the Claude view narrowed to a list | nothing |
| The Search screen | Find, widened to everywhere; `#/search` opens it | nothing |
| "Recently added" as `recent=1` | a view | nothing |
| The phone `⋯` menu's eight destinations | Browse | nothing |
| Thirteen row components | one row | the answer box inside waiting cards and question rows (7.3) |
| Phone chips and desktop property rows | one line of chips | the desktop's labelled rows |
| The tablet dialog and the calendar dialog | a page or a pane, by width | the dialogs |
| Six conversation blocks | one transcript | nothing |
| Six reply mounts, six wordings | one composer whose placeholder names the effect | nothing |
| Eight find inputs and the palette | the line | nothing |
| Sort, segment and the History switch kept per device | the address and the view | nothing |
| `P` cycles, `R` is Repeat, `D R L T` open the detail | a picker, `Shift+R`, verbs on a selection | the blind cycle |
| The usage card | the Claude view's header line, which opens to the card | nothing |
| Words in 1.8 | the word list in 3.4 | the retired words, kept as aliases |

Nothing is cut. Where a fold takes something off the screen it is named in the last column, and the one
that changes a daily habit is an Ask Alex entry.

### 5.3 The migration never strands Alex

1. **No big switch.** Every ticket ships a working app and rebuilds `web2/dist/`.
2. **A surface is removed only by the ticket that ships its replacement.** That ticket's closing comment
   lists every control of the old surface and where each one went.
3. **Addresses keep working.** `#/all`, `#/cal`, `#/chat`, `#/search`, `seg=`, `recent=1`, `project=`,
   `pt=` and `/t/<id>` stay as aliases with a test, because notifications, the Android shell and the short
   link use them.
4. **CLI words keep working.** Retired words stay as aliases.
5. **Every port has an equivalence test**: the old function and the new record return the same items in
   the same order, on the fixture and on a copy of the real database in a temp data dir.
6. **Words change last, in one step**, after Alex has answered 7.1. He never sees half a rename.
7. **The seeds reproduce today's navigation.** The first visible difference is one Alex causes himself.
8. **The Claude view is ported after the detail has the composer and advance**, so replying never gets
   slower in between.

## 6. Build order

One ticket is one session. The standard for every ticket: Playwright tests; real screenshots at 412x915,
800x1280 and 1440x900 of every screen touched, before and after; `web2/run build` and `web2/dist/`
committed with the source; `ZZ test …` tasks only, in a temp data dir; the parity rule for any new route.
A ticket that turns out bigger does a coherent part and files the rest.

1. **Verb table as data.** Read: `web2/src/keymap.ts`, `web2/src/keyboard.ts`,
   `components/CommandPalette.tsx`, `components/RowSheet.tsx`, `magictodo/cli.py`, `cli_tasks.py`,
   section 4.5. Done means: one table holds every verb's name, kinds, value, key, CLI word and inverse;
   the `?` sheet, the palette and the long-press sheet read their labels and keys from it; a test fails
   when a verb is named anywhere else. Today's words are kept, so nothing looks different.
2. **Filter terms.** Read: `web2/src/lib/query.ts`, `magictodo/query.py`, `tests/cases/query.json`,
   `web2/src/data/selectors.ts:149`–`:230` and `:254`–`:326`, `magictodo/views.py:95`–`:124`, section
   4.1. Done means: the
   new terms work in both parsers with shared cases, and a test shows that `claudeGroups`, `readyRows`
   and `blockedGroups` can each be written as queries that return the same items.
3. **Views as data.** Read: `magictodo/savedviews.py`, `web2/src/lib/sort.ts`, `use-sort.ts`,
   `lib/router.ts`, `tests/test_parity.py`. Done means: a view record has sections, group, caps, header,
   badge, icon, key and a built-in flag; the built-ins are seeded and printed by `todo view list`;
   `todo view show` and `todo view pin` exist; sort, group, layout and section are read from the address,
   and the `mtd.sort.*` values are carried over once. Nothing looks different.
4. **The row.** Read: section 4.3, `components/TaskRow.tsx`, the components listed in 1.3. Done means:
   one `Row` and one status function with a table test; it replaces `TaskRow` on Today, Tasks, Ready,
   Blocked and Search.
5. **The engine.** Read: section 4.1, `screens/Ready.tsx`, `Blocked.tsx`, `selectors.ts:134`–`:230`.
   Done means: one component draws a view record (sections, caps, "Show all", the section in the address,
   the count line, the empty state, the no-duplicates rule); Ready, Blocked and Recently added are records
   and their screen files are gone; equivalence tests pass.
6. **Tasks and Calendar on the engine.** Read: `screens/Everything.tsx`, `Calendar.tsx`,
   `CalendarWide.tsx`, `CalendarMonth.tsx`, `components/FilterBar.tsx`, `docs/find-filter-sort.md`. Done
   means: Tasks is a record grouped by list; week and month are layouts of the engine; Calendar is a
   record; the calendar chip is the row at its small size.
7. **Today on the engine.** Read: `screens/Today.tsx`, `selectors.ts:60`–`:132`. Done means: Today is a
   record with its sections, the upkeep line and the week strip as its header; the equivalence test with
   `todayGroups` passes on the real data copy.
8. **Detail, part one: one frame.** Read: section 4.4, `screens/TaskPage.tsx:218`–`:531` (top bar, chips,
   property rows, notes, the chore body) and `:766`–`:903` (the three reply bars and the page),
   `components/Editors.tsx`, `components/ReplyBox.tsx`, `components/ChatAttach.tsx`. Done means: the parts
   come in the fixed order; properties are one line of chips at every width; one composer is mounted once
   with the placeholders of 4.4; `PropertyRows` is gone.
9. **Detail, part two: one conversation.** Read: `TaskPage.tsx:532`–`:765`, `screens/ChatPage.tsx`,
   `web2/src/App.tsx:230`–`:298`, `components/Pebble.tsx`, `docs/chat.md`. Done means: a Claude task and a
   chat draw the same transcript; tickets and questions open in the same frame; page or pane by width
   alone; the header shows position with previous and next; advance works with its preference; the first
   paint makes no request.
10. **Claude on the engine.** Read: `screens/Claude.tsx`, `screens/Project.tsx`, `components/Jobs.tsx`,
    `docs/design-v3-phone-watch.md` section 3.3, sections 4.1 and 4.8. Done means: the Claude view is a
    record; `seg=` and `project=` links open the right section or filter; the usage card is the header
    element; at 412x915 the first screen shows at least six Needs you rows; the before and after
    screenshots are in the closing comment. If Alex answered no to 7.3, a Needs you row keeps a reply
    box that unfolds in place.
11. **Chats view.** Read: `screens/Chat.tsx`, `ChatPage.tsx`, `docs/chat.md`. Done means: one Chats view
    with the docked composer and its option chips; `#/chat` and the segment link open it; chats still
    appear nowhere else and still do not count as unread.
12. **Navigation from pins.** Read: `components/Nav.tsx`, `screens/ScreenHeader.tsx`, section 4.2. Done
    means: the bar, the rail, the sidebar and the chords are generated from the pinned views; Browse
    opens from the title, the find button and a pull down; dragging a pin changes all four; a checklist
    shows each of the old menu's eleven items and where it went.
13. **The line: find.** Read: `components/FilterBar.tsx`, `screens/Search.tsx`, `screens/Chat.tsx:98`,
    `docs/find-filter-sort.md`, section 4.6. Done means: one input narrows the open view, widens to
    everywhere, keeps its text in the address and offers "Add as a task" when nothing matches; the Search
    screen, the filter box and chat search are gone, with `#/search` as an alias.
13b. **Find inside an item** (`docs/design-skimmable-output.md` 2.3). Read: that doc, `components/Thread.tsx`,
    `lib/brief.ts`, `components/Frame.tsx`. Done means: with an item open, the line finds inside it (matches
    highlighted, folds holding a match open, `n of m`, Enter next) and takes `part:`, `from:` and `has:file`
    terms that narrow the conversation; the same on a ticket's frame.
    *Built 2026-11-18* (`lib/itemfind.ts`, `components/ItemFind.tsx`; reuses `splitFind` and `brief`). Decisions: `/`
    (and the rail's Find) opens the item's line when the detail is a page (under 1200 px, the list out of sight);
    beside the list `/` stays the list's, and the detail bar's Find button opens the item's line at every width.
    The text is local to the page (not in the address, not remembered); Esc clears, then closes. Several words
    highlight each (an "or"; a list ANDs them to pick rows). Matches use the CSS Custom Highlight API, so React's
    DOM is untouched; a fold holding a match opens (`useFold(text)`). `part:` shows only those parts of Claude's
    messages (no gist), `from:me|claude`, `has:file` (attachments or an ARTIFACT line); a mistyped term stays a
    word and finds nothing. On a ticket, comments narrow by `part:` and `has:file` only (a comment has no author,
    so `from:` is ignored) and earlier comments holding a match show.
14. **The line: do, go and pick.** Read: `components/CommandPalette.tsx`, `components/Editors.tsx:27`–`:83`
    (the picker) and `:397`–`:561` (the Move and Blocked by dialogs),
    `components/ProjectPicker.tsx`. Done means: verbs and commands run from the line; view names rank
    first; Move, Blocked by, tags, dates and the project picker are the line with a verb chip; the hint
    list appears after `g`.
    *Built 2026-11-18* (`components/CommandPalette.tsx` is the line's Do and Pick, `components/LinePicks.tsx` the
    pick bodies, `lib/pickday.ts` reads typed days, `goMatches` in `lib/find.ts` the Go rows; `ui.pick` / `ui.openDo`
    in `ui-state.tsx`). Do: mod+K, or `>` typed first in the find line; verbs for the selection or the open task
    with their keys, plus Save view…, Pause all jobs (asks first), Settings, and Go to pins (with their `g` keys),
    then saved views, lists and tags. Go: in the find line, matching view/list/tag names show as "Go to X" rows
    above the list (the open view left out); Enter takes the focused row, the arrows move between them and the
    list. Pick: Due date…, List…, Tags…, Priority…, Move to…, Blocked by… and Folder… become a chip beside the
    target ("N selected" for several); the line then asks for the value, Backspace on an empty line goes back to
    Do, Esc closes. Due reads "fri 5pm", "3d", "nov 20", "20" (keeps an existing time, has No date and a Repeat…
    row that opens the repeat popover); Tags stays open so several can be toggled or typed ("#a #b"); priority
    takes 1/2/3. The old popovers (Due, List, Priority, Tags, Folder) and the Move / Blocked by dialogs are gone,
    and the detail's chips, the `d` `l` `t` keys and Chat's project chip open the line (`d` `l` `t` no longer
    open the task). Calls made: the phone uses the same top dialog, not a bottom sheet, so the keyboard does not
    cover the choices; Repeat and Model stay popovers (a structured editor, not one value); `s` keeps the Snooze
    dialog and `p` still cycles priority (new keys are UI 15); a saved view is pinned; no API change.
15. **Verbs everywhere.** Read: `web2/src/keyboard.ts`, `components/RowSheet.tsx`, `components/touch.tsx`,
    section 4.10. Done means: every verb works on a selection with the detail closed; `.` repeats; the new
    keys work; the long-press sheet, the selection bar, the hover buttons and the swipes come from the
    verb table; the table test covers them.
    *Built 2026-11-18* (`components/verbRun.ts` is the one runner every surface calls; `lib/lastverb.ts` holds the
    last verb for `.`; `SURFACES` and `short` names in `verbs.ts`, icons in `components/verbIcons.tsx`). Keys: `P`
    opens the Priority pick (1 Important, 2 Normal, 3 Someday) instead of cycling; `B` Blocked by; `⇧R` Repeat;
    `R` Reply (Claude's tasks, chats and tasks with a run only); `A` Add a subtask; `F2` Rename; `⇧C` Chat with
    Claude; `⇧I` / `⇧U` Mark read / unread; `.` the last verb with its value on what is selected now (the
    selection, else the cursor's task). `u` stays undo. All act on the selection with the detail closed; none opens
    the task. The long-press sheet is `SURFACES.sheet`, the desktop and phone selection bars `SURFACES.bar` /
    `phoneBar`, the row's hover button `SURFACES.hover` and the swipes `SURFACES.swipe`; `tests/verbs.test.ts`
    checks every id there is a verb, that the components draw from those lists, and that every key in the table
    is handled in `keyboard.ts`. Calls made: Repeat is now a line pick too (the usual intervals or a typed "3w",
    "every 10 days", "monthly"; a new repeat counts from completion, each task keeps its own), with "More options…"
    opening the full editor on the task's page, and Due's Repeat row opens that pick; Reply, Add a subtask and
    Rename are text picks in the line (Rename opens holding the title, Add a subtask stays open for the next); the
    sheet keeps Important and Someday as one-tap values of the Priority verb (a tick shows the one set, tapping it
    again goes back to Normal) and gained Due date…, Chat with Claude, Tags…, Blocked by… and, on an unread run,
    Mark read; both bars gained More, which opens Do in the line, and below 1280 px the desktop bar shows only Done and Not today in words (the rest are icons with their names as tooltips) so it fits a tablet; the swipe's snooze is to tomorrow (the table's
    default), `s` keeps the Snooze dialog; `.` does not repeat Reply or Rename (a message cannot be unsent; a title
    is one task's); verbs that act at once end a selection, while the line's value picks keep it so several edits
    chain on the same tasks; the words themselves are unchanged (renaming them is item 18). No API change.
15b. **Chat about anything** (`docs/design-skimmable-output.md` 2.3). Read: that doc, `components/ChatAbout.tsx`,
    `magictodo/chat.py` (`quote` is built). Done means: Chat about this (`Shift+C`) works on every row kind and on
    a view (a `view` chat meta: name, query, the ids shown, written into the prompt; `todo chat --view`);
    selecting text in any frame offers "Chat about this" with the text quoted.
    *Built 2026-11-18* (MTD-o673qf). `Shift+C` (`keyboard.ts` `chatKey`) picks its target in this order: a text
    selection inside a frame (that item, the text quoted); selected rows; the open ticket or question pane
    (`?pt=`); the cursor or open task; else the list on screen, a view chat. Task rows of every kind (chores,
    Claude tasks, chats, calendar chips) go through the cursor. Ticket and question rows are not cursor
    targets, so they get it from their pane: an icon in its bar (`ticket-chat`) and `Shift+C` while it is open.
    The frames mark themselves (`data-chat-about` on TaskPage, `data-chat-ticket` on the ticket pane). Any
    selection in one gets a floating "Chat about this" button (`components/SelectionChat.tsx`): below the
    selection on a phone, clear of its own copy bar. A view chat opens `#/chat?view=&vq=&vids=` with an
    "About this list" card. Its meta is `chat.view = {name, query, ids}` (ids capped at 300, unknown ids and
    tickets dropped). The prompt lists up to 120 items with their ids. The CLI is `todo chat --view NAME`, a
    saved view, resolved by `views.list_rows`. On a phone, a view chat comes from the line (palette item "Chat
    with Claude about <view>", shown when nothing is chosen). The header "Chat with Claude" buttons stay plain
    new chats. A quote now goes with a ticket or view chat too, not only with `--about`. Screenshots:
    `docs/design-v2/chat-about-{view,selection,ticket}-*.png`.
16. **Add inherits the view.** Read: `components/CaptureBar.tsx`, `magictodo/capture.py`,
    `docs/design-v3-phone-watch.md` section 3.1, section 4.7. Done means: Add opens with the view's filing
    terms as removable chips and never with `who:`; if Alex answered yes to 7.2, typed terms are
    recognised in the app's Add box and nowhere else.
17. **Other kinds of item.** Read: `screens/History.tsx`, `components/Pebble.tsx`, `components/Jobs.tsx`,
    `magictodo/history.py`. Done means: changes, tickets, questions and jobs are drawn by the row and
    listed by the engine; History is a view with find and `by:`; each change's button is named by its
    inverse.
17b. **Files view and briefs on tickets** (`docs/design-skimmable-output.md` 2.2, 2.3). Read: that doc,
    `magictodo/artifacts.py`, `components/Pebble.tsx`. Done means: `kind:file` rows (every ARTIFACT, newest
    first, the task or job as second line) in a Files view with the line; a ticket's comments and a History
    entry's long text fold by the brief rule (newest as a brief, older as gist lines).
18. **Words.** Waits on 7.1. Read: section 3.4, `magictodo/nl.py`, `nlguard.py`, the CLI files. Done
    means: the verb table and every UI string use the word list; the CLI accepts the new words and keeps
    the old as aliases; the `todo-nl` prompt is generated from the table and may still only run `todo`; a
    test greps the UI and the help for retired words.
19. **Look.** Read: `web2/src/index.css`, section 4.11. Done means: sentence-case headers; no strings
    joined with dots; no cards around list items; colour only where 4.11 allows; mono only for ids, keys
    and code; focus rings and reduced motion checked on every view.
20. **Lists and projects as one.** Waits on 7.4. Read: `magictodo/route.py`, `magictodo/views.py`,
    `components/ProjectPicker.tsx`, README "Routing", section 3.5. Done means: a derived list facet (own
    list, else the folder's project, else none); Tasks groups Claude's work under its list; Move… offers
    lists with folders; `project:` is an alias of `list:`; no stored data changed.

Afterwards, not ticketed here: v3's Android widgets, tile and watch should read the pins rather than name
screens. `docs/design-v3-phone-watch.md` needs a note saying so before any of its tickets start.

Tickets 1 to 3 change nothing Alex can see. The first visible gains are 4 (calmer rows), 9 (answering
with advance) and 10 (the Claude view). If the work has to stop early, stopping after 10 leaves a
coherent app.

## 7. Ask Alex

Four decisions. Each has a default that the build follows if he does not answer, except where a ticket
says it waits.

1. **The words.** Use the word list in 3.4? The visible changes: "Snooze" replaces "Not today" and
   "Resting"; every box that writes to Claude says "Reply"; "Week" becomes "Calendar"; "job" means only
   a scheduled job. Recommended: yes. Ticket 18 waits for this.
2. **Typed terms in Add.** When Alex types `#fun` or `due:fri` in the app's Add box, should the app set
   the tag or the date, and should it then take those terms out of the title? This touches his 2026-11-12
   decision that captures are saved exactly as typed (todo njqt). Recommended: yes to both, for typed
   captures in the app only, with the raw text kept in the capture record. If no, Add still inherits the
   view's chips and nothing is parsed. **Taken at the default (yes) in UI 16, 2026-11-19** (Alex's "don't ask me" rule); turning it
   off is one line in `CaptureBar.tsx` (`typedTerms`).
3. **Answer boxes inside list rows.** Waiting cards and question rows have an answer box in the list
   today. In this design a row is one line; replying means opening the item, answering in the composer,
   and the next item opens by itself. Recommended: yes, remove the boxes from rows. It shows about seven
   waiting tasks on the first phone screen instead of two, with Claude's whole question in view when
   answering. If no, a Needs you row keeps a reply box that unfolds in place.
4. **Projects shown as lists.** Should the folders Claude works in appear as lists, so that "Lists" in
   the sidebar holds both `house` and, say, `magic-todo`, and a finished Claude task is filed under its
   project instead of under nothing? Recommended: yes, as a derived facet with no data change. Ticket 20
   waits for this. **Taken at the default (yes) in UI 20, 2026-11-19** (Alex's "don't ask me" rule); undoing it
   is `query.list_of` / `lists.ts listOfChain` returning the own list only.

### Build notes

- UI 1 (MTD-7hn72v, 2026-11-18): the table is `web2/src/verbs.ts`. Today's words are kept (the table says
  "Not today…", "Mark done", "Move to…"), so the retired words move in ticket 18 by editing one row each.
  "Done" selection phrases read "Done (3)"; priority phrases stay "Mark 2 Someday". The `?` sheet's Act and
  Edit groups are generated from the table. `tests/verbs.test.ts` fails when keymap.ts, keyboard.ts, the
  palette or the long-press sheet spell a verb name; `tests/test_verbs.py` checks the CLI words exist. Not
  yet table-fed (later tickets): TaskPage chips and top bar, History lines, the selection bar, swipes, `todo-nl`.
- UI 2 (MTD-eq4f6d, 2026-11-18): the terms of 4.1 are in `web2/src/lib/query.ts` and `magictodo/query.py` with shared
  cases (`tests/cases/query.json`, now with Claude tasks and a `runs` list). Calls made: `needs:me` is "run state
  waiting or the `needs-alex` tag" (a task with no run record is derived from itself, as `deriveRuns` does);
  `is:snoozed` is the precise Blocked-screen rule and `is:hidden` is NOT merged into it (it also counts
  subtasks of a snoozed parent and resting chores; the CLI word alias comes with ticket 18); `start:` looks up
  the parent chain like `startsOn`; the Claude states and `is:chat` count as status words (they drop the
  default "open" rule; `is:chat` is the only way to match a chat); `kind:`/`by:` parse, and on tasks only
  `kind:task` matches (ticket, change and job rows come with the engine). `tests/viewqueries.test.ts` shows
  `readyRows` = `is:ready`, `blockedGroups` = `is:blocked` + `is:snoozed`, `claudeGroups` = `is:running`,
  `is:queued start:none`, `is:queued start:any`, `needs:me`, `is:finished is:top` (+ `is:unread` count), and
  `openChats` = `is:chat`. Not yet equal by query: `todayGroups`, `recentlyAdded` (engine tickets); a queued
  reply on a snoozed task is "scheduled" by query but "queued" in `claudeGroups` (it has a reply). Node
  tests now load app modules through `web2/tests/register.mjs` (alias and extensionless imports).
- UI 3 (MTD-m4prwm, 2026-11-18): a view is a record in `saved_views` (migration 15: slug, key, icon, sections, group_by,
  header, badge, builtin). The nine built-ins are `magictodo/builtin_views.py`, seeded in the same table with negative
  positions, with the section queries of 4.1; their `sort` is '' (the screens' own order) so nothing looks different, and
  `todo view reset` puts one back. `todo view show|pin|reset` and `GET /api/views/{name}`, `POST /api/views/{name}/reset`
  exist (PUT also takes `position`). Calls made: the app lists only non-built-in views in the chip row, sidebar and palette
  until the navigation reads the records (UI 7); no built-in can be removed; sort/group/layout/section are read from the
  address (`lib/viewparams.ts`; `layout` is read as `layout` or the calendar's old `v`, and `v` is still what the switch
  writes), `sort=default` means the screen's own order on purpose, and the view record's sort is each screen's default
  (`lib/sort.ts` `setViewSorts`); `mtd.sort.*` device values are moved once into the matching built-in's sort when it has
  none (Search's is dropped: not a view); the checklist's `subtasks` sort stays on the device (not a view). Group and
  section are parsed but nothing reads them until the engine (UI 5).
- UI 4 (MTD-i4pv04, 2026-11-18): `web2/src/components/Row.tsx` is the one row (`TaskRow.tsx` is gone; Row.tsx also holds `CheckCircle`, `RowGroup`, `SectionHeader`) and `web2/src/lib/status.ts` the one status function (`statusOf`, the `STATUS` table of glyph, tone and filter word) and the one when (`whenOf`); `tests/status.test.ts` is the table test, `test_row_status_and_when` the browser test. Calls made: slots are glyph, `!`, title, second line, when, as 4.3; no pills (late is coral text, the repeat dash on circles is now Snoozed's, repeat has its own mark); a spark or cross or square is not tickable, a tap opens; Claude's finished work shows a lime check that opens; second line is the question (Needs you), the step (Running) or the result (unread finished), else the meta in the order context, list, repeat, subtasks, tags, files, estimate/time, cost; the Blocked glyph has a bar and its tooltip names the blockers (the lock badge is gone). Row's tablet layout is the phone's. "Added 2 h ago" is the when on Just added/Recent. Not done here: Mark read as the swipe (needs the seen verb in the row; UI 12), chats' last message as second line, Claude/Pebble/History/Jobs/Calendar rows (later tickets). `web2/run shots` gained `ready` and `blocked` scenes. Snooze text on rows is now "back Mon" (was "not today · back Mon").
- UI 5 (MTD-8rladv, 2026-11-18): the engine is `web2/src/lib/engine.ts` (pure: `evaluate(record, ctx, {typed, group,
  section, cmp, lists})` returns sections of rows; `countLine`; `ownOrder`) and `web2/src/screens/ViewScreen.tsx` draws
  any record: Ready, Blocked and Recently added are records now and `screens/Ready.tsx`, `screens/Blocked.tsx` and
  Tasks' recent branch are gone. `web2/src/data/builtins.ts` is the shipped records for the app before `/api/views`
  answers (a python test keeps it equal to `builtin_views.py`). Equivalence: `web2/tests/engine.test.ts` runs the records
  against the frozen hand-written rules (`web2/tests/legacy-views.ts`, `selectors.recentlyAdded`); browser test
  `test_engine_draws_view_records`. Calls made: Recently added's query is `is:any is:top has:capture created:<14d`
  (`has:capture`, a new term in both parsers and the shared cases: "Alex entered it"; migration 16 moves the shipped
  query, a changed one stays) and its 14 days are counted by day, not to the minute; it has its own address `#/recent`
  (`#/all?recent=1` is rewritten to it; the Tasks Recent chip and Today's Just added link go there). Ready is grouped by
  list as its record says; Blocked's sections are named Blocked and Snoozed (were "Waiting on a task"/"Waiting for a
  date") and their per-row note lines ("Waiting on X", "Back Sat Nov 14") are dropped: one-line rows (the glyph's
  tooltip names the blockers, the when says "back Sat"). The count line is the header's second line ("2 blocked, 1
  snoozed", else "17 tasks"); the filter bar counts only while a filter is on (`FilterBar quiet`) and the old count at
  the header's right is gone. A cap counts rows after nesting; Show all writes `?section=<slug>`, the header becomes the
  section's name and "All of <view>" goes back. Group sections are generated as queries (list in the store's order,
  status, due, who, priority, tag, day) and only split the view's own items; a view narrowed to one value of its group
  facet groups by status. The empty state text and its one action are a per-slug table in ViewScreen (a record field
  can come when Alex makes views by hand). Not done here: the Python side of the engine (`todo view show` listing a
  record's items: MTD ticket filed), Today/Claude/Tasks as records (their tickets).
- Engine in Python (MTD-klgv97, 2026-11-19): `magictodo/engine.py` is engine.ts over `query.py`, rule for rule
  (`evaluate`, `count_line`, the own orders, the group sections, `derive_lists` = `lists.deriveLists`). Each task's
  `order` is its place in the app's list (`views.tree` over every task), `modified` from the store. Lists are UI 20's derived ones (`query.list_of`, `derive_lists` with `pebble.folder_keys()`). Callers:
  `todo view show NAME --items [-q FILTER] [--group G] [--section SLUG]` and `GET /api/views/{name}/items?q&group&section`
  (`engine.items`: sections with `count` and only the shown rows, each with id, depth, context, title, list, due,
  priority, status, assignee). The app keeps its own engine (it evaluates offline); the route is there for the
  widgets, watch and scripts. Agreement: `tests/cases/engine.json` (30 cases over query.json's tasks: every
  task-only built-in, typed widening, caps, focus, nesting, each group) is run by `tests/test_engine.py` and
  `web2/tests/engine.test.ts`; its expectations were made by the app's engine and Python matched them all. Not
  ported: a view's chosen `sort` (`lib/sort.ts`); every built-in has none, so Python lists in the view's own order.
- UI 6 (MTD-nh17hc, 2026-11-18): `screens/Everything.tsx` is gone; Tasks (`#/all`, alias `#/tasks`) is the `tasks` record drawn
  by `ViewScreen` (group: list, order = hand order else due, open before done). ViewScreen carries what Tasks had: the
  fold tree (`lib/fold.ts`, same device keys), drag and drop (drop targets on the list headers), "Your order · sort by
  due", the quick chips, the layout switch, Recent, Save view and a saved view's sort. Calls made: the record's
  `is:active` hides resting (snoozed) tasks, which live in Blocked > Snoozed and under the Resting chip; a status typed
  on the spot (Show done `is:any`, Resting `is:hidden`) replaces `is:active` instead of ANDing with it (engine, `widens`);
  Tasks keeps its list header on one list's page (every other view narrowed to one list groups by status); a task
  shows under a matching subtask's ancestor only when the ancestor matches too (rule 4, was "ancestors ride along").
  `#/calendar` is `#/cal`; Calendar reads its record's layout as the default. The Calendar half was split off (MTD-kud8kw, next).
- UI 6b (MTD-kud8kw, 2026-11-18): week and month are layouts of the engine: `lib/callayout.ts` (`calendarLayout(kind, ...)`,
  `layoutRange`, the month helpers, the No date tray's `undated`) is the Calendar record (group: day) placed on days. It
  wraps the day rule of `data/agenda.ts` (projected repeats, past completions from the event log, the Overdue tray,
  Claude's line), which only it reads: `Calendar*.tsx` and `SpreadButton` import `CalLayout`/`CalItem` from the layout
  module (`web2/tests/callayout.test.ts`). The calendar chip is the Row at its small size: `<Row size="chip">` (glyph,
  title of up to two lines, repeat/list/late line; the wide week) and `size="mini"` (glyph and one-line title; a wide
  month cell); both keep drag-to-a-day, Ctrl-click select and the tick. Calls made: the layout stays a thin wrapper over
  agenda.ts rather than moving the day rule into engine.ts, because the Python side (`magictodo/agenda.py`) shares its
  case files and the two must change together; projected and done items stay their own small drawings (they are not
  tasks to tick). Not done: ViewScreen drawing week/month itself (the layout switch still routes to `#/cal`, which reads
  the record's layout), and the Python side of the layouts.
- UI 7 (MTD-jsrznm, 2026-11-18): Today is the `today` record drawn by `ViewScreen` (`screens/Today.tsx` is gone; its week strip,
  Claude line and jobs strip are `components/TodayHeader.tsx`, drawn because the record's `header` is `week`). The section
  queries now say the screen's rules (migration 17 replaces the shipped ones; a Today Alex changed stays): `is:active`
  everywhere but Next up (which takes resting chores by `start:none,due`), `-#upkeep` on the day sections, `-p:low` on No date,
  `is:top has:capture` on Just added. `web2/tests/today.test.ts` compares the record with `todayGroups` on the shared cases and,
  with `MTD_TODAY_DATA=data/tasks.json`, on a copy of the real data (same sets in every section; run once, passes). Calls
  made: Upkeep and Housekeeper are the record's sections, drawn as one folded line each after the other sections (ViewScreen's
  `FOLDS`); "Due today" is drawn even when empty ("Nothing else today."); Just added is first in the record so it claims a
  fresh capture that is also due (todayGroups listed it in both and the screen hid one); an Important or No date cap is the
  engine's "Show all N" (its own page, "All of Today" back), not an inline "N more"; the phone's Next up keeps its day lines;
  a dated subtask under a dated parent in the same section is drawn under it (todayGroups dropped it); Claude's dated tasks
  no longer show on Today (`who:me`; todayGroups listed them in the day sections); the header's "N due" and "N this week" are
  each section's own query over the filter (`countOf`), so they ignore what an earlier section took. Section order is
  `ownOrder`'s (due date; Just added and No date newest first). `todayGroups` stays for the navigation's counts
  (`Nav.tsx`) and the task page's advance until pins read the records (UI 8).
- UI 8 (MTD-s3mwo7, 2026-11-18): the task page is one frame (`TaskPage.tsx` `PARTS`, `Frame`): header, properties, notes,
  subtasks, conversation, files, history, each a `[data-part]` drawn only when it holds something; chores (`ChoreFrame`)
  and Claude's tasks (`JobFrame`) fill the same parts. The properties are one wrapping line of chips at every width
  (`PropertyChips`; `PropertyRows`, `Prop` and the Claude switch row are gone). One composer is mounted once under the
  page (`Composer`; `PinnedReply`, the answer bar and Tell Claude are gone), its placeholder and route from `lib/composer.ts`
  (`composerFor`, table-tested in `web2/tests/composer.test.ts`). Calls made: Done/Not today, the resting and archived
  banners and the job's status line are header; Blockers sit under the chips in properties; Time and the created/id line
  are history. The conversation part holds, in time order, the thread, the Needs you question (after the thread; the page
  scrolls it into view on open until UI 9 opens at the last message), the now card, a failure, the result, the activity
  or the log, and Run again/Take back. Deliverables, attachments and scratch files are files. Due, repeat, priority and
  tags have no chip while empty and sit behind one `+` chip with empty notes; picking one draws its chip and opens its
  picker (their keys still work); List is always a chip on a top-level task, who ("Claude"/"Claude has it") always,
  model and folder when Claude has it. The Chat chip is gone (Chat sits beside Send and in the … menu). When Alex's words
  are in the conversation, "What you asked" folds to one line so they aren't shown twice. Placeholders beyond 4.4 are
  mine: running "Message Claude while it works…", a pending reply "Add to your reply…", other runs "Reply to Claude…",
  a run with no session "Add to what you asked…" (hands back). No composer when read-only, archived, or offline with a
  session to reply to. The composer's footer line is hidden on the phone. Left as they were: the empty Attachments
  buttons and the subtasks' add row (UI 9/10 decide), ChatPage's own placeholder (UI 9). Moving the notes above the
  subtasks moved the subtasks down on a chore with notes; the MTD-45b7fi phone check now measures the chips' bottom.
- UI 9 (MTD-lutage, 2026-11-18): one conversation. A Claude task and a chat draw the same transcript in the task page's
  frame (`TaskPage.tsx`; `ChatPage.tsx` keeps only the shared chat pieces): Alex's words and Claude's text are
  messages, the steps between two messages fold into one line per stretch of work (`3 steps · Writing x.md`, opens to
  the steps), and a running stretch is the live line under Claude's last message. Built cache-first from the notes
  and the run's steps; the NowCard, the Activity list and Claude's log are gone, run meta and Time sit in history.
  Status, result, failure, "Stopped by you." and the Needs you question are messages in the conversation. The page
  opens at the start of Claude's last message (`useOpenAt` in `components/Frame.tsx`). Tickets and questions open in
  the same frame (`TicketPane` in `Pebble.tsx`: header, properties, notes, conversation; an inline expand in the row
  is gone) with a pinned composer: "Answer…", the recommended default as the suggestion above it. Page or pane by width
  alone (`isPage`): under 1200 px a full-screen page (`DetailPage` in `App.tsx`), from 1200 px the pane; the tablet
  dialog and the desktop calendar dialog are gone (the week narrows while an item is open, `lib/calwide.ts`).
  Position and advance are `lib/advance.ts` (`positionIn`, `arm`, `decide`; `web2/tests/advance.test.ts`): each list
  states its sections as it renders (`ui.listCtx`: ViewScreen, Claude, Search, Project), ids mixing tasks and
  `<project>:<id>` tickets. Calls made: a subtask keeps its crumbs and adds "i of n"; previous / next and advance replace
  the history entry so Back is the list; the Questions section holds unanswered ones only, so an answer advances; a
  reply to Needs you advances (the pane closes when the section is empty); Mark read is not a verb that arms (opening
  marks read, after paint); j/k on a page step through the list. The advance preference is per device, on by default
  (Settings, This device: "Open the next item after Done, Archive or a reply"; off = back to the list). First paint
  makes no request: detail fetches, mark-read and the Time load run after paint (`afterPaint`), and the Finished row
  no longer marks read on tap.
- UI 10 (MTD-ab3n27, 2026-11-18): Claude on the engine. `Claude.tsx` is a thin wrapper: old addresses redirect
  (`lib/claudeaddress.ts`), `seg=system` stays a page, everything else is `ViewScreen slug="claude"`. Calls made: the
  record's base query is empty (a handed-back task is not assigned to Claude, so `who:claude` hid Needs you) and Finished
  is `is:finished is:top` (migration 18, shipped records only); Questions and Tickets come from Pebble, not tasks, so
  ViewScreen draws them beside the engine's sections; `project=<key>` becomes `q=project:<key>`; the old
  `magictodo:claude-seg` value is ignored; Mark all read is not undoable; `seg=running` opens Running only (Queued is its
  own section); Queued is oldest first, other sections newest activity first; swipe right on an unread row marks it
  read (no Shift+I); the "launches today" text left the header; a running row's clock is to the minute; finished rows
  show the result's first sentence (plain text) and stopped ones "Stopped by you"; Chats links go straight to `#/chat`;
  `/` on Claude focuses its filter box. Answer boxes, WaitingCard, the segment bar, the project page and the project
  group fold are gone; an answered question leaves Questions (its page is at `?pt=<project>:<id>`, with Take back).
- UI 11 (MTD-375g4z, 2026-11-18): Chats is one view (`screens/Chat.tsx` `NewChat`, `#/chat`; `seg=chats` already redirected
  there): a `ScreenHeader` "Chats" with the count line ("N open"), the search box over every chat, all open chats as rows
  (no "Recent chats" heading, up to 50), and the composer docked at the bottom. Its options are chips above the box (the
  project picker, shown unless the chat is about a task or ticket; Incognito, a `role=switch` chip; "Erase" appears with it),
  not form rows (the intro line is gone); the "About" cards show only when opened from a task or ticket, which keeps the
  old back-arrow header. Calls made: no per-chat second line yet (the last message as second line stays for UI 13);
  Chats stays out of every other list and out of unread. `web2/scripts/shots.py` `claude-chats` now shoots `#/chat`.
- UI 12 (MTD-8oqqgo, 2026-11-18): navigation is the pinned views. `web2/src/lib/pins.ts` (+ pure `pinlist.ts`, tested in
  `tests/pins.test.ts`) turns `store.pins` (pinned records by position) into addresses, icons, the lit pin and the chords;
  `BottomTabs` (first four pins + the add button), `Rail`, `Sidebar` (every pin, then Lists and Tags), the `g` chords
  (`g` + the view's letter, or `g 1`..`g 9` by place; `p`, `o`, `s` are never taken) and the `?` sheet's Go-to group all
  read it; after `g` a small list of the letters shows (`ChordHint`). `components/Browse.tsx` is Browse: a cmdk dialog
  "Find or go to…" with Pinned (numbered, "on the bar above" after the fourth), the other views, Lists, Tags and System
  (Settings, Commands, Gestures and keys), narrowed as Alex types, Enter opens the first match, and "Search everything for
  …" goes to the Search screen until UI 13 replaces it. It opens from a phone title (a button with a chevron), the new find
  button, a pull down at the top of the list (touch drag of 90 px, `usePullToBrowse`) and, on a tablet, the rail's Browse
  button; on desktop the sidebar is Browse, left open. Dragging a pin in Browse (HTML5 drag) calls `PUT /api/views/NAME`
  `{pinned, position}`, so bar, rail, sidebar and chords change together; each row also has a pin/unpin button. Calls made:
  migration 19 pins the five built-ins that were unpinned (Calendar, Ready, Blocked, Recently added, History) once, so the
  day this ships nothing moves; Alex's own pinned views follow the nine and appear in the rail and sidebar (the sidebar's
  separate Views block and the chip-less "Bookmark" list are gone); Blocked keeps its lock icon (the record says `hourglass`);
  the rail keeps Search and Settings at the bottom (Settings is the System page, no pin); the desktop sidebar keeps its
  Search button. The `⋯` menu is Refresh and Gestures (Keys off the phone): Sort is its own header button, Group, Layout and
  Save view stay on the screens' chips, and Select starts from a long press, so those were not moved into the menu. Pins do
  not carry per-pin badges beyond the built-ins' (Today due, Claude waiting/unread/quota, Ready, Blocked): the `badge` field
  is not read yet. Checklist of the old `⋯` menu's eleven items: Chat with Claude -> the Chats pin (and the Chat button on
  every item); Search -> the find button (Browse, "Search everything") and `/`; Calendar, Tasks, Ready, Blocked, History ->
  pins in Browse (Tasks on the bar); Settings -> Browse, System; Gestures -> the `⋯` menu and Browse, System; Refresh ->
  the `⋯` menu; Commands -> Browse, System (and Ctrl/Cmd-K). `web2/run shots` gained `browse` and `chord-hint`.
- UI 16 (MTD-nxglcy, 2026-11-19): Add inherits the view. `web2/src/lib/filing.ts` (pure, `tests/filing.test.ts`):
  `viewChips(q)` takes the positive one-valued terms of the open view's filter that can be set on a task (list, tag,
  priority, one due day, `under:` parent); `who:`, negated, many-valued and status terms never come along, nor `every:`
  (a view of repeating chores should not make every new task repeat). The open view is the Tasks screen's or the calendar's
  `q` (a saved view opens there with its query); the other built-ins file nothing. On the phone sheet the view's list,
  due today and `p:high` preset its own List, Today and Important chips; the rest (tags, another day, Low, Under) are
  removable chips beside them. The tablet/desktop bar shows them all as removable chips while it is open (before, the
  bar applied a view's list silently). A removed chip stays removed until the view changes. **7.2 taken at its default
  (yes)** under Alex's 2026-11-18 "don't ask me" rule: in the app's Add box only, whole-word `#tag` (with a letter, so
  "#4471" stays a ticket number), `list:x`, `due:<one day>`, `p:high|low` and `every:<interval>` become dashed chips and
  leave the title; tapping one leaves it in the text as a word; a line of nothing but terms is saved whole. Typed terms
  win over the view's and the sheet's chips. The capture record keeps the line as typed (`POST /api/capture` gained
  `tags`, `every` and `typed`, the raw line; `capture.save` puts `typed` in the record and `text` in the title). Voice,
  the watch and the Keep note are never parsed. "From inside a task: under <task>" is left to the task's own Add step
  box: on the phone the task page covers the + and on desktop the list's bar sits beside the open task, so filing every
  Add under the open pane would surprise; a view's `under:` term does carry. Not done: highlighting the terms inside the
  text as typed (the chips show them instead). `web2/run shots` gained `capture-inherit` and `capture-typed`.
- UI 17 (MTD-k6qnao, 2026-11-18): Other kinds of item. `web2/src/lib/items.ts` (pure, `tests/items.test.ts`) is the
  engine for changes, tickets, questions and jobs: it evaluates a view record over a plain list of them with the task
  engine's rules (the view's filter and what was typed narrow every section, first matching section wins, `group: day`,
  caps, focus). Terms that apply: every kind `kind:`, words (and scattered letters), `title:`, `/regex/`; changes `by:`
  and `created:`; tickets `project:`/`list:`, `is:question|open|done`; jobs `is:open|failed`. A term that does not apply
  to a kind finds nothing (as `kind:change` finds no task), so its negation finds all. `is:question` joined both parsers'
  `IS` (tasks never match it) with shared cases. `ItemRow` (components/Row.tsx) is the row for them: the task row's
  slots and sizes (glyph, title clamped to two lines, second line, when), the item's own buttons, a tap or Enter opens.
  Questions and tickets (components/Pebble.tsx `AskRow`, `TicketRow`) and jobs (`JobRow`) are drawn by it; the Claude
  view lists its questions and the project's tickets through `selectItems`, so what is typed in its find line now
  narrows tickets too (part of MTD-9w4hc1). A ticket's P0/P1 shows as the row's `!` prefix instead of the P pill.
  **History is a view**: the built-in record `history` is `kind:change by:me` (migration 20 moves an unedited record
  from `kind:change`), drawn with the shared find line; the old "Show Claude's changes too" switch is gone and its
  chips Mine / Claude's / Everyone write a typed `by:` that replaces the record's (`by:me,claude` is everyone). `by:me`
  is Alex's own hands (`history.MINE`: web, android, watch, keep, ha, cli); `by:claude` is every other source
  (Claude's sessions, phrase edits, the housekeeper's Keep ticks, tests) so the two cover everything. The server
  narrows to one `by` (`GET /api/history?by=`, `todo history --by`), so a page of 100 is 100 of the right changes;
  find also goes to the server as `q` once typing rests, which searches the whole log (MTD-2plvgl; the app still
  filters what came back, fuzzy title matches included, so each keystroke answers at once). **Each change's button is named by its inverse**:
  the server gives each row a `verb` (`history.verb_of`: done, snooze, add, archive, unarchive, move, reorder, claude,
  takeback, due, priority, list, rename, notes, repeat, tags, else edit) and `verbs.ts undoName` reads that verb's
  inverse name (Not done, Back on the list now, Archive, Unarchive, Take back from Claude, Due date back, …; "Undo" when
  there is none). Not done, filed as tickets: jobs opening in the detail frame with their runs as the conversation (they
  still expand inline; the expanded row now shows the purpose and "N runs, $X this week"); swipe left to undo a change
  row; the find line on the Pebble screen (rest of MTD-9w4hc1); find over all of History on the server.
- UI 17b (MTD-n18ad3, 2026-11-19): Files view and briefs on tickets. **Files** (`#/files`, `web2/src/screens/Files.tsx`)
  is the built-in record `files` (`kind:file`, pinned, key `g f`, icon file-text; migration 21 seeds it) over the
  item engine: every deliverable a Claude run named with an ARTIFACT line, across tasks and jobs, newest first in one
  flat list (no day groups: the "when" column carries the date). The server lists them
  (`artifacts.recent`, `GET /api/artifacts?limit=`, `todo files -n`); Alex's own attachments (`attached=1`) are
  not deliverables and are left out. A row: glyph by type, the label as title, the task title or "Job NAME" as the
  second line (plus the file name on wider screens, or "file is gone"), when. A tap opens the file the way a task's
  Files list does (in-app reader, a tab, or its Drive page on the phone); a separate list button opens the task it
  is filed under (none for jobs; opening the job is left for the job-frame ticket). Terms on `kind:file`: words
  (label, path or URL, the task or job), `/regex/`, `created:`. **Ticket comments** (`components/Pebble.tsx`
  `Comments`) fold by the brief rule: oldest first, each older one an `OlderSays` gist line (now exported from
  `Thread.tsx`), at most 5 before "N earlier", the newest a `ResultCard` (gist; for you, next, changed open; the rest
  folded by heading). The list is a `minmax(0,1fr)` grid so a long gist truncates instead of widening the pane.
  **A History entry's long text** did not exist, so the server now gives each `/api/history` row a `detail`
  (`history.detail`: the notes a task was added with, Claude's result, or what a notes change appended; the whole
  new notes if they were rewritten; capped at 4,000 characters) and the row shows it beneath as an `OlderSays` line.
  A result-only edit now reads "Claude's result". Shots: `ticket-comments`, `files`, `history-claude` (new;
  `shots.py` seeds three comments on a ticket and six artifacts with `MAGICTODO_LIFE_ROOT` at the temp life/);
  the before shots of ticket-comments showed every comment as full markdown, and Files and the History detail did
  not exist.

- UI 17b job frame (MTD-7i2hc4, 2026-11-19): **a job opens in the detail frame** like a ticket, as `?pt=job:<name>`
  (`components/Jobs.tsx` `JobPane`; App.tsx picks it by `isJobPane`; a page under 1200 px, the pane from 1200 px). Calls
  made: the job rides the ticket's `pt` param with a `job:` prefix rather than a new param, so open, close, Back,
  advance and the wide calendar's rules work unchanged (no Pebble project is called `job`; `routeProject` and the
  chat key skip it). Parts: header is the name and the verbs Pause / Resume, Run now (managed jobs only, the existing
  retry route; it reads Retry when the job last failed; an external job is run by its own timer, so it has none)
  and Edit; properties are the state pill, schedule, "N runs, $X this week", last run, ends, kind; notes are the
  purpose, why it is in its state and what it may do; the conversation is its recent runs oldest first (status,
  when, summary, cost; a tap opens the run's steps), Claude's words for the newest run as the result card and older
  ones as gist lines, the newest marked `data-last-claude` so the frame opens there; files are what its runs
  delivered. **Edit is the composer** ("How should this job change?", Send): it starts a chat with what was typed
  plus the job's name, purpose, schedule, state and the `todo job set` / `show` / `pause` commands, in the folder
  of its latest run, and opens the chat. A form over `todo job set` would need a new API route with parity; the
  chat is the MVP and can become a form later. The row no longer expands inline (the `JobRuns` block is gone).
  Files gained a job button beside a job's deliverable that opens the job. Test: `test_job_opens_in_the_detail_frame`.

- UI 18 Words (MTD-onh84c, with MTD-764qqh, 2026-11-19): the word list in 3.4 is applied. **Verb table**
  (`web2/src/verbs.ts`): Snooze… (short Snooze, inverse Unsnooze), Move…, Give to Claude / Take back (CLI
  `todo edit --assign claude` / `none`), Add, Chat (palette "Chat with Claude"), Mark read (CLI `todo read`); each
  verb gained `said`, how Alex says it, retired words included ("not today X"). **UI**: about 30 files in
  `web2/src` (Snoozed chip for Resting, Unsnooze for "Back on the list now", Reply on every box that writes to Claude,
  Needs you for Claude waiting on Alex, Find for Search, Add for New task, Files, Tasks for Everything, Calendar for
  Week); `web2/tests/words.test.ts` fails when a retired word is back in a UI string (one allow-list entry: Pebble's
  "Ask Alex" title prefix, which is data). The palette's lowercase keywords keep the old words so typing them still
  finds the verb. **CLI**: `todo read` (with `seen` as an alias); `--priority` takes important / normal / someday
  as well as high / low / none; help says snooze, not "not today" or "hidden"; `todo list` lines say "snoozed until";
  `tests/test_verbs.py` greps every command's help for retired words. **History** says "Snoozed until Sat Nov 14" and
  "Added" (was "Captured"; capture stays only the CLI's word). **todo-nl**: the prompt's verb section is generated
  from the table (`nl.verb_words`), listing only verbs whose command the guard allows (`nlguard.WRITE_COMMANDS`), so
  it can still only run `todo`. **HA**: the due notification's button is "Snooze: <title>" and its reply "Snoozed:
  X. Back Tue" (scripts.yaml, automations/todo.yaml; dated copies beside them; reloaded). Calls made: a resting repeat and
  a snoozed task are the same thing to Alex, both "Snoozed"; `is:hidden` stays the wider filter internally.
  Waiting meaning blocked-on-a-task became Blocked (Projects screen). Not done here: project/folder → List (ticket 20);
  Chats keep the placeholder "Message…". Known failures that predate this change: `test_phone_today_is_alexs_list` (7 rows
  fit, not 9: the before shot shows the same 7 with the pace card) and the `ask` scene in `web2/run shots`.
- UI 19 Look (MTD-mbpuwu, 2026-11-19): 4.11's look applied across ~50 files in `web2/src`; the tokens in `index.css`
  are unchanged. **Case**: every header and group label is sentence case with no letter-spacing (the 11 px uppercase
  labels became 12 px; section headers 13 px semibold fg-2, the count beside them). **Dots**: no text is joined with
  "·": count lines use commas ("3 due, 2 this week", "Live, host"), a title and its sub are two spans with a gap
  ("Today" "Fri Nov 13"), History rows show the verb then the rest, a count beside a label is just the number
  ("Comments 3"); the server's History text still carries " · " and is split, never re-joined. **Cards**: `RowGroup`
  is hairlines between rows on the black canvas (no rounded box, no raised fill; rows are `bg-canvas`), and the ad-hoc
  carded lists (Settings, subtasks, history and blockers on a task, files, jobs) follow it; a single panel (a note, a
  result, a composer, a sheet) stays a card. **Colour** only in the glyph column (status glyphs, check circles,
  sparks, status dots, a step's icon), the when slot (row when, the due badge, a calendar's "late since"), the one
  primary button, plus focus, selection, switch-on, links in notes and the live dot. Removed from section headers
  (`SectionHeader`'s `tone` now draws nothing), counts and count lines, nav icons and counts, pills and badges in
  second lines (`Pill` keeps only `late`), tinted step and question cards (now `bg-well border-line`), the Claude
  send and chip buttons, error text (the icon keeps the colour), "Needs you" and brief titles, repeat in the meta
  line. **Mono** only for ids, keys and code (timestamps and the priority number use `tnum`). **Focus and motion**:
  the global `:focus-visible` ring and the reduced-motion rule in `index.css` already covered every view; the new
  browser test checks both. Tests: `web2/tests/look.test.ts` (sources: no uppercase or letter-spacing, no "·" or "•"
  in code outside comments and the History split, `font-mono` only in files listed with what they show in mono,
  `RowGroup` and `SectionHeader` carry no card or colour); `tests/test_web.py::test_look_colour_only_in_glyph_when_and_primary`
  (every view at 412 and 1440 px: no uppercase text, no dot joins, no hue outside the allowed places) and
  `::test_look_focus_ring_and_reduced_motion` (Tab reaches nothing without a ring; with reduced motion no animation runs
  longer than 1 ms). To pass it, the Find fields' `focus-within` border is now `fg-4` (was `line-strong`, too faint)
  and the column Resizer, whose focus mark is its accent bar, carries `data-focus-mark`. `web2/scripts/shots.py` now
  logs a broken scene as FAILED and carries on; the same 14 shots fail before and after this change
  (`chat-about-ticket`, `pebble-ask`, `pebble-projects`, `priority-key`, `swipe`, `swipe-snoozed`,
  `select-handle-drag` at some sizes), so their PNGs in `docs/design-v2/` are older. Calls made: the overdue bar in the task's pace chart,
  a step's timeline icon, the usage meter and the Approve button keep colour (glyphs / primary); `data/jobs.ts`
  state tones survive only on the dots. Rebased onto the Google Calendar events (MTD-28uk08): the week's day
  headers read "Mon 9", not "MON 9" (`dayName` no longer upper-cases; `look.test.ts` now also flags a computed
  `.toUpperCase()`), and an event's hover title joins with commas.

- UI 20 (MTD-mw94ha, 2026-11-19): lists and projects as one, a derived facet; no stored data changed. Took 7.4 at its
  default. **The facet**: a task's list is the nearest own list in its chain, else the project of the nearest folder
  (`assignee_cwd`): the deepest Pebble project at or above it, by pebble.py's key (folder name, or parent-name when
  two share one); paths compare by the part after `life/`, so `~/gdrive/...` and the Insync path agree (life/ itself is a project too, the shallowest: todo bj8h); else none
  (Inbox). Python `query.project_of` / `query.list_of` (cached on the Ctx; `pebble.folder_keys()` loads the keys, `{}`
  on any error); TS `data/lists.ts` `projectOf` / `listOfChain`, the Ctx's `listOf`, fed by the store's new
  `folders` (PebbleProvider pushes `view.projects`). **Filter**: `project:` is an alias of `list:`; a value with a
  `/` still matches the folder path's end (old `?project=` links). `views.select(list=)` and `todo list --list` use
  the derived list. **Tasks** grouped by list puts Claude's work under its project (the before shot had "Calendar:
  show the week's repeats" in Inbox; now under Magic-todo); the section header and sidebar show `FolderGit2` for a
  list with a folder, counts include derived members; rows outside list grouping show the derived list.
  **Move… / List…** offer every list plus every project not already a list, each with its folder
  (`movableLists`, `data-folder`); choosing one sets the task's `list` to the project key, like any list (the folder
  is not changed: moving a chore into a project list does not make it Claude's). **Routing**: a top-level Claude
  task whose own list is a project key runs in that project with no haiku call (`route.list_folder`). Calls made:
  with no Pebble registry (tests, a fresh machine) a folder has no list, so nothing changes there; Keep and the
  housekeeper mirror stay on the own list; `agenda.ts` / `callayout.ts` (calendar) don't group by list and keep
  the Ctx without folders. Tests: `tests/test_query.py` (project_of, list_of), `tests/cases/query.json` (shared
  cases), `tests/test_route.py`, `web2/tests/lists.test.ts`, `tests/test_web.py::test_lists_and_projects_as_one`.
  Shots: `everything`, `browse`, `filter-sheet` re-taken; new `project-list` (all sizes) and `move-project` (tablet,
  desktop).

## 8. Risks and what was not verified

Risks:

- **The Claude view is the most used screen, and v3 chose segments over one scroll on purpose.** Sections
  with caps and "Show all" are meant to give both. It is ported tenth, after the row, the engine and the
  detail are proven on quieter screens, with before and after screenshots.
- **Advance can surprise.** After Done on a chore's page, the next chore opens instead of the list. One
  preference turns it off, and chores are ticked from the list anyway.
- **Key changes** (`r`, `p`, `/`, and `d t l` no longer opening the detail) break habits if Alex has
  them. Desktop keyboard use was not measured.
- **The Unread pile** (about 104) becomes more visible as its own section. "Mark all read" is the answer;
  if it stays ignored, the section's cap can drop to one line.
- **Two parsers.** Views as data lean harder on `query.ts` and `query.py` agreeing. The shared cases must
  grow with every term; a term without a shared case should fail a test.
- **The engine's cost.** A view evaluates up to eight queries over about 1,200 items on every live event.
  That should take a few milliseconds, but it was not measured. Ticket 5 should measure it.
- **The line does four jobs.** If the mode chip is missed, text typed for one purpose lands in another.
  The rules in 4.6 (Enter never adds from Find, text is never dropped) are the guard; the Playwright tests
  must cover them.
- **Twenty tickets** is a long road. The order is chosen so that any prefix of it leaves a consistent app.

Not verified:

- The queries in the built-in views table are intents. Today's rules have details that only the
  equivalence tests will pin: upkeep inherited from a parent, "resting" tasks in Next up, how `who:me`
  treats the housekeeper's list, whether `tag:` looks at ancestors.
- How `needs:me` should be defined exactly (the run's waiting state, the `needs-alex` tag, or both), and
  where a failed run sits today.
- Whether the Tasks screen's Week and Month switch shares code with Calendar.
- Exact CLI flags in the verb table (`todo edit --assign`, `--every`).
- The Android shell: its start address, the share target and the planned widgets against view addresses.
- Tablet use (177 requests in the period) and whether anyone would miss the dialog.
- Whether a reply can be recalled before the dispatcher picks it up.
- How far offline queuing goes beyond the reply box.
- Anything on Alex's phone, speakers or watch. All measurements were taken in headless Chromium at
  412x915 against the live app, read-only.
- No new screenshots were taken for this doc, so `docs/design-ground-up/` does not exist. The pictures
  cited are the seeded ones in `docs/design-v2/`; the live measurements came from scratch shots that hold
  real task titles and were kept out of the repo.
- UI 13 (MTD-2pp2d3, 2026-11-18): the line's Find mode is `components/FindLine.tsx` (one input with its mode chip, the typed text in
  the address as `q`, 200 ms debounce, term completion, the `.*` toggle; used by `FilterBar` on every list screen and by Chats),
  `lib/find.ts` (`splitFind`: words and #tags vs key terms, reusable by 13b) and `components/Everywhere.tsx` (`useEverywhere`,
  the widened results; was the Search screen). Arrows move the keyboard cursor through the shown rows without leaving the input,
  Enter opens the focused one (the first when none), the count reads "2 of 62", under the line "Everywhere: N more (other open,
  done, archived, chats, tickets)" with Tab (or a click) widening to everywhere: `in=all` in the address, the list's body is
  replaced by the results, the chip becomes "Everywhere ×" (back to the list). An empty find offers "Add as a task" (the text
  exactly as typed; nothing is added by Enter). `#/search?q=` is an alias of `#/all?q=&in=all`; the Search screen, the old filter
  box and Chats' own search box are gone; `/`, the rail/sidebar Find, Browse's and the palette's "Search everything" all go to
  the line (`ui.focusSearch`, `ui.findEverywhere`). Calls made: the phone shows the line only after the Find button (or `/`,
  rail) or while it holds text, so it costs no space otherwise (the docked-above-keyboard placement is not built); plain
  words show in the line, not as a chip (a mistyped key still shows as the dashed chip); the funnel sheet stays as the
  structured picker until UI 14; Go-to rows (view/list/tag names inside the line) are UI 14 (Browse still does that);
  the widened results are not sortable (best match, frecency); widening is not offered on the calendar. Chats keeps its
  server and "Ask Claude" matching behind the same line.

