# Magic to-do: the calendar and one filter language (design, 2026-11-16)

Written for Alex's todo task xr10:

> Week or maybe even month calendar view of tasks including within a project or various filtery capabilities like that think about how they should work carefully really do some future design thinking

This is the design to build. It follows `docs/design-v2.md` and `docs/design-v3-phone-watch.md`:
taste calls are made here and written down, not asked. Nothing in it is built yet. The tickets
are in section 11, in the order to build them.

Two things are designed, and the second carries the first:

1. **A calendar**: a week and a month, in a different shape on the phone than on a wide screen.
2. **One filter language** that the calendar, Everything, Today, Ready, Search, the `todo`
   command and voice all share, with saved views on top of it.

No task field is added. One small table is added (saved views).

## 1. What the data says (measured 2026-11-16, live database)

- **Few tasks have dates, and almost all of those repeat.** 179 open tasks (79 top-level).
  34 have a due date. 29 of the 34 repeat, 28 of them from completion. None has a time of day.
- **The repeats are slow.** Intervals: 1w ×6, 2w ×5, 3w ×2, 1m ×5, 3m ×6, 6m ×3, 1y ×2. Nothing
  repeats faster than weekly. By list: house 15, housekeeper 8, coffee 6. 14 carry `upkeep`.
- **The other five dated tasks are mostly Claude's.** Three `Watch:` tasks, one ticket for Claude
  to run, and one real future date (order alstroemeria, 2027-01-02).
- **Only the next due date is stored, so the future looks empty.** 11 are overdue, 16 fall
  between today (Mon 16) and Sunday, 3 in the week after, and 4 in the eleven weeks after that.
- **This week is mostly upkeep.** Of those 16, 3 are the housekeeper's and 2 are Claude's. Of
  Alex's 11, 8 carry `upkeep` (filters, coffee maker parts, alarms). Of the 11 overdue, 7 are his.
  Projected forward (each chore done on its day), the same 29 repeats give 6 to 15 a week for
  the next twelve weeks.
- **There are no minutes to add up.** `/api/timing` predicts a time for 80 open tasks: 78 are
  Claude's jobs and steps. None of the 30 dated chores has a prediction, an estimate or a timed
  run. The 27 estimates that exist sit on subtasks (23) and Claude jobs (4).
- **Completions are data, and nearly all of them are Claude's.** The event log starts
  2026-11-09. In those 7 days people ticked 7 real tasks (web 6, CLI 1; tests excluded). Claude
  finished 148 top-level jobs, between 1 and 61 a day, and 1,119 `done` events counting steps.
- **For Claude, `hide_until` is a start date.** 11 open tasks are hidden: 5 are chores resting
  until their next due, 6 are Claude's `Watch:` and `Re-check:` tasks waiting for a day (4 of
  those have no due date at all).
- **Nothing on this machine reads Alex's Google Calendar.** Home Assistant has no calendar
  entity (`GET /api/calendars` returned `[]`), and there is no calendar skill.
- **A phone column is about 50 px.** 412 px, less two 16 px margins and six 4 px gaps, over 7.
  That holds a day number and a bar. It does not hold a title.

## 2. What a calendar is for here

Dates in this app are soft. 28 of the 29 repeats count from completion, so "due" means "it has
been long enough", not "it must be this day". A calendar here is a **plan, not a schedule**. It
answers four questions, in this order:

1. **What is coming this week, and which day will I do it?** The week. This is the main view.
   Moving a chore to Saturday is the main act.
2. **When do things come round again, and where do they pile up?** The month. It only works
   with projected repeats (section 1: the stored future is 4 tasks), so the two ship together.
3. **When did I last do it? What got done that day?** Past days show completions, not what was
   once due. The past of a to-do list is what was done.
4. **What is Claude waiting to do, and when?** One line per day. Claude finishes up to 61 jobs a
   day; drawn one by one they would bury the chores.

It is not for hours of the day (no task has a time) and not for a minutes budget per day (no
chore has a number). Both are in section 10.

One thing it gives that no list can: **the completion rule becomes visible.** Tick "Clean
toilets" two weeks late and its chip jumps three weeks from today, and every projection after it
shifts with it.

## 3. What sits on a day

One rule, used by the week, the month, the phone agenda, `todo agenda` and voice.

- **A task's day** is its `due` date. If it was snoozed past that (`hide_until` later than
  `due`), its day is the `hide_until` day, marked "late since Nov 12". If it has no `due` but is
  hidden until a later day, its day is that day (kind `wake`: this is how Claude's `Re-check:`
  tasks appear). A task with neither is not on the calendar.
- **Overdue** (its day is before today): not drawn on its old day. It sits in an **Overdue
  tray** at the top of today. Past days are for what was done.
- **Projected** occurrences of a repeating task: its day plus 1, 2, 3… intervals (from today if
  it is overdue), inside the range shown and at most 12 months ahead. Drawn hollow with a `~`,
  no tick circle, not draggable. A tap opens the real task. The legend says what they are:
  "~ if done on time". For `from: completion` they are the best case: every late tick pushes
  them later.
- **Done**: today and past days show what was completed that day, from the event log (`done`
  events), as ticked dim rows. A repeating chore shows on every day it was done.
- **Claude**: one line per day, not chips. Ahead: "✦ 2 start" (Claude's tasks whose day it is).
  Behind: "✦ 28 finished" (top-level jobs only). A tap lists them. With the filter `who:claude`
  they become ordinary chips, which makes a calendar of what Claude is waiting on.
- **Housekeeper** (Sam's list): off by default, as on Today. Turned on (`who:me,housekeeper`)
  her chores get their own tint and fold to one line per day, "Housekeeper · 4".
- **Upkeep**: shown as ordinary rows, not folded as on Today. Today folds it to keep a do-now
  list short. Here it is the content: 8 of Alex's 11 dated tasks this week (section 1). Folded,
  six of the seven days would show a fold line.
- **Subtasks**: a dated subtask shows on its own day with its parent's title as context. It is
  left out when an ancestor is on the same day (the rule `todayGroups` already uses).
- **Time of day**: a timed task sorts first in its day and shows `17:00`. There is no hour grid.
- **Chats and archived tasks**: never.
- **Load**: each day shows its count. It also shows minutes ("4 · ~35m") only when every one of
  Alex's tasks that day has a prediction; a partial sum would read as the whole. Today that is
  no day (section 1); ticket 12 gives the chores estimates.

## 4. The screens

One new screen, `cal`: `#/cal?v=week|month&d=2026-11-16&q=<filter>`.

### 4.1 Phone week: an agenda, not a grid

```
‹  Nov 16 – 22  ›            Week ▾   ⏷      48 px: range, Week/Month, filter
 M    T    W    T    F    S    S
 16   17   18   19   20   21   22            sticky strip, 7 cells ~50 x 52 px
 ▆    ▃    ▁    ▅    ▁    ▃    ▁             bar = how many that day; today ringed, and its
                                             bar includes the overdue, in the late colour
OVERDUE 7 · oldest 5 days              ›     folded above 5 rows
TODAY · MON 16
 ◌ Clear out the fridge          ↻ 2w · House
TUE 17 · 2
 ◌ Clean dishwasher filter       ↻ 1m · House
 ◌ Replace coffee maker mask frame and…  ↻ 3m · Coffee
 ✦ 1 starts                            ›     Claude's Watch: task for that day
WED 18 · 1
 ◌ Washing machine cleaning cycle ↻ 1m · House
THU 19 · 3
 ◌ Replace towels                ↻ 1w · House
 ◌ …
WED 25                                       an empty day is one 32 px line
```

- **Seven columns of titles do not fit at 50 px, so the phone week is a list of days.** The
  strip above it is the grid's useful part: the shape of the week at a glance, a scrubber (tap a
  day to scroll there), and the target for moving things (section 5).
- Rows are the normal task rows: tick circle, swipe right done, swipe left Not today, long-press
  for the action sheet. Nothing new to learn.
- **The week starts today**, like Today's Next up, and runs seven days. `‹ ›` step a week.
  The list keeps scrolling: past Sunday the next week loads and the strip follows.
- **Scrolling up from today shows the past**: each day's completions, dim and ticked.
- **Empty days stay**, one thin line each, so the week's rhythm shows and there is always a day
  to move something to.
- The header, strip and filter row take about 140 px of the 915. The list gets the rest.

### 4.2 Phone month: a small grid over one day's list

```
‹  November 2026  ›          Month ▾  ⏷
 M    T    W    T    F    S    S
 ·    ·    ·    ·    ·    ·    1
 2    3    4    5    6    7    8             past days: a dim tick count
 9   10✓1 11   12✓3 13✓3 14   15
[16]  17   18   19   20   21   22            dots: ● stored, ○ projected; a number above three
 7!●  ●●   ●    ●●●  ●    ●●   ●             today: the overdue count, in the late colour
 23   24   25   26   27   28   29
 ●    ●●   ○    ○○   ○    ○○   ○
THU 19 · 3                                   the picked day's list, same rows as the week
 ◌ Replace towels                ↻ 1w · House
 ◌ Replace RO/DI filter cartridges ↻ 6m · House
 ◌ Replace coffee maker tube             ↻ 3m · Coffee
```

- The grid is a map (about 300 px tall); the list under it is where things are read and done.
  Tap a day to pick it. Swipe the grid sideways for the next month.
- Month rows start on **Monday**, so Saturday and Sunday sit together. Chores get planned around
  the weekend as a block.

### 4.3 Wide screens: week as seven columns

```
            Mon 16 · 1    Tue 17 · 2    Wed 18 · 1    Thu 19 · 3   …  Sun 22 · 1
┌─────────┐ ┌──────────┐  ┌──────────┐  ┌──────────┐  ┌──────────┐
│OVERDUE 7│ │Clear out │  │Clean     │  │Washing   │  │Replace   │
│ Wash CP…│ │the fridge│  │dishwasher│  │machine   │  │towels    │
│ Vacuum… │ │↻2w House │  │filter    │  │cleaning  │  │↻1w House │
│ Fish t… │ │          │  │↻1m House │  │cycle     │  │Replace   │
│ …       │ │          │  │Replace   │  │↻1m House │  │RO/DI fil…│
│NO DATE ›│ │          │  │coffee maker mask…│  │          │  │↻6m House │
│         │ │          │  │✦ 1 starts│  │          │  │+1        │
└─────────┘ └──────────┘  └──────────┘  └──────────┘  └──────────┘
```

- **The grid needs 140 px a column, so it shows when the content is 980 px wide or more**
  (desktop; a tablet lying down). Narrower (a tablet standing up, 800 px) gets the phone agenda
  with wider rows.
- A chip is a title of up to two lines, its repeat and list, and the tick circle.
- A tray on the left holds **Overdue** and a folded **No date**. Both are things to drag onto a
  day. Dragging an undated task onto a day is how it gets its first date.
- A `+` in a day's header opens the capture sheet with that day set as due.
- **In the calendar a task opens as a dialog, not in the right-hand pane**, on desktop too. The
  third pane would leave about 110 px a column.
- Today's `WeekStrip` (tablet and desktop) stops being decoration: each cell opens the calendar
  on that day and takes a dropped task. It switches to the day rule in section 3. Today it
  counts housekeeper chores, which Today's own lists leave out.

### 4.4 Wide screens: month

A 7-column grid of weeks. A cell shows up to three one-line titles, then "+4". Projections are
hollow. Past days show ticks. Chips drag between days. Clicking a day's number opens the week
starting there.

### 4.5 Where it lives

- **Phone:** the bottom bar already has six slots, so the calendar does not get a seventh.
  It is reached from Today's header (the "N this week" count becomes a button), from the `⋯`
  menu, from Everything's layout switch (**List · Week · Month**, which keeps the filter), and
  from saved views (section 6.5).
- **Tablet and desktop:** a Calendar entry under Today in the rail and sidebar, a command
  palette action, and the live WeekStrip.

## 5. Moving things

**One write: change `due`.** It is the `PATCH due` the task page already sends (`todo edit TASK
--due sat`), through the same outbox, undone from History. No new route.

- **Wide screens: drag a chip to a day.** `DragLayer` gets a third kind of target, a day, next
  to row and list. Several selected chips move together. Dropping on a past day does nothing.
- **Phone: tap, don't drag.** A drag across a list that also scrolls is slow and misfires. Two
  ways instead:
  - Long-press a row, **Move to…**: the next seven days as cells (with their loads, like the
    strip), then Next week and Pick a date. One tap.
  - **Select** some rows and the strip's cells turn into targets: tap Sat and it says "Move 3
    to Sat 21". This is also how the overdue tray is cleared.
- **Hiding follows the date.** A new rule in `ops.edit`, for every writer: when an edit changes
  `due` and does not itself set `hide_until`, and the task was hidden (resting until its old due,
  or snoozed) with the hiding ending on the old due day or after the new one, then `hide_until`
  becomes the new due day, or is cleared when that day is today or earlier. A task is never
  hidden past the day it was moved to. Nothing that was not hidden gets hidden.
  Read in the code today: moving a resting chore to an earlier day leaves it hidden until the
  old date, so it surfaces already late (section 12).
- **A repeating task: only this occurrence moves.** For `from: completion` nothing else is
  stored; the projections redraw from the new day, and the day it is ticked decides the next.
- **`from: due` (one task: "Take bins to the curb", weekly).** Changing its `due` would move
  every later one too, because the series steps from the stored date. So a drop on a **later**
  day snoozes it instead (`hide_until` = that day, `due` kept): it shows on the new day marked
  late, and the series keeps its Thursdays. A drop on an **earlier** day does nothing: tick it
  early and the next one is unchanged.
- **Not today (snooze) stays as it is**: the date is kept and the task comes back late. Moving
  on the calendar is a new plan; snoozing is "not now, and it is still late".
- **Overdue pile-up.** The tray folds above 5 rows. Select all, tap a day. A **Spread**
  button (ticket 13): oldest first, each onto the day in the next seven with the fewest tasks,
  the earlier day on a tie; Alex's only. It is a button with a visible result and an undo per
  move in History, never automatic.
- **Dropping on No date** clears the date of a task that does not repeat. A repeat needs one.
- **By voice and by Claude:** `todo edit toilets --due sat`. `bin/todo-nl` already turns "move
  toilets to Saturday" into that.

## 6. Filters: one language

### 6.1 What "within a project" means

Tasks have no project field, and three things already play the part. Each gets one filter term.
Nothing is added to the model.

| Alex might mean | It is | Term |
|---|---|---|
| An area of life | the list | `list:house` |
| A job with parts | a task and everything under it (26 top-level tasks have open subtasks) | `under:nfx5` |
| A code project of Claude's | the folder a job runs in (`assignee_cwd`, passed down to subtasks) | `project:noisedose` |

- **No `project` column.** A fourth grouping would start empty and need filling by hand; 115 of
  179 open tasks have no list as it is.
- Every task with subtasks, every list header and every Project page gets **Calendar** and
  **Filter to this**, which set the term. That is "calendar within a project".

### 6.2 The language

Terms are separated by spaces and **all must match**. `-` in front means not. A comma inside a
value means or (`list:house,coffee`). Quotes hold a value with spaces. Any word that is not one of
the keys below is a text word, matched in title and notes as Search does now.

| Term | Matches |
|---|---|
| `list:house` | in that list, or under a task that is. A task with no list in a chain is in the list of its folder's project (`list:magic-todo`; UI 20, `query.list_of`). `list:inbox` = neither |
| `#fun` or `tag:fun` | has the tag, or sits under a task that has it (`views.has_tag`) |
| `who:me` `who:claude` `who:housekeeper` | Claude's = `model.is_claudes`; housekeeper = in her list; me = neither |
| `p:high` `p:low` `p:none` | priority (Important, Someday, neither) |
| `is:open` `is:done` `is:any` `is:archived` | status. `any` = open or done, not archived |
| `is:active` `is:hidden` | not hidden / hidden until a later day (snoozed or resting), or hidden with Hide (`todo hide`, docs/design-panes.md 4.5): a Hide-hidden task, and its subtasks, match no other filter, except while its Claude run is waiting on Alex or failed |
| `is:due` `is:ready` `is:blocked` | exactly `views.is_due`, `views.ready`, the Blocked screen |
| `is:repeating` `is:top` `is:leaf` | has a repeat / no parent / no open subtasks |
| `due:<range>` | the due date. `due:none`, `due:any`, `due:overdue` |
| `done:<range>` `created:<range>` | the last completion / creation day. `done:` matches open repeats too |
| `every:<3w` `every:1m` `every:none` | the repeat interval |
| `est:<20` `est:15..30` `est:none` | the estimate, in minutes |
| `under:nfx5` `under:"small trash cans"` | that task and everything beneath it (id, or a name as `todo show` takes) |
| `project:noisedose` | the same as `list:noisedose` (UI 20: a project is a list with a folder). A value with a `/` still matches the end of the folder path |
| `has:notes` `has:subtasks` `has:files` `has:capture` | what it carries (`capture`: Alex entered it: typed, said or added to Keep) |
| `is:unread` `is:running` `is:queued` `is:failed` `is:stopped` `is:finished` | Claude job states (UI 2, design-ground-up-ui.md 3.3): `finished` = done, failed or stopped; `unread` = a finished top-level job Alex has not seen. Taken from the run states the caller gives (`Ctx(runs=)`, web2 `deriveRuns`), else from the task itself (open + assigned to Claude = queued, done + assigned = done) |
| `needs:me` `needs:phone` `needs:watch` | `me`: waiting on Alex (run state waiting, or the `needs-alex` tag); `phone`, `watch`: the tag of that name |
| `is:chat` `is:snoozed` | a chat with Claude (the only way to match one) / its own start day is in the future, no parent snoozed, not a repeating chore resting until its due day. `is:hidden` stays as it was (parent chain, resting chores included) |
| `start:` | the day it may start: the latest `hide_until` of it and its parents when that is after today, else none. Dates as `due:`, plus `start:due` = a repeating chore resting until its due day |
| `kind:task\|ticket\|change\|job` `by:me\|claude` | task is the only kind these two evaluators hold: `kind:` matches tasks only when it names `task`; `by:` (who made a change) matches no task |
| `vacuum` `"water change"` `title:mask` | text |

**Ranges.** A day is anything `dates.parse_due` takes (`today`, `tomorrow`, `sat`, `+3d`,
`2026-11-20`) plus `-3d` for the past.

- `due:sat` is that day. `due:mon..fri`, `due:..sat` (up to and including, so overdue too),
  `due:+1m..`.
- `<` reads "within" and `>` reads "beyond". `due` looks forward: `due:<2w` is everything due in
  the next two weeks, overdue included. `done` and `created` look back: `done:<7d` is done in
  the last seven days.

**Defaults.** With no status word a query means open and not archived, hidden ones included.
Chats never match. Each screen and command then applies its own base (Today's sections,
Ready's rule, `todo list` showing only what is not hidden). A status or `who:` word in the query
replaces that base, so `todo list -f is:hidden` works. (In the app, Today, Ready and Blocked keep their base and offer "Open in Tasks" instead: `docs/find-filter-sort.md`, 2026-11-17.)

**Decided while building it (MTD-seqgtt, 2026-11-17; `magictodo/query.py`, `web2/src/lib/query.ts`, cases in `tests/cases/query.json`):**

- **Bad terms are text.** A known key with a missing or unknown value (`is:foo`, `due:xyz`, `list:`) is a text word, so the chip shows it as text and finds nothing. Quoted words are always text (`"list:house"`). Keys and enum values are case-insensitive. `-` alone, or `#` alone, is text.
- **Status.** `is:open` = open and not archived; `is:done` = done and not archived; `is:any` = either; `is:archived`. With none of these a task must be open and not archived. Any `is:` status word (also, not negated, `is:unread\|running\|queued\|failed\|stopped\|finished\|chat`) or `who:` word makes `overrides_base()` true: the screen drops its own base. Chats (tasks with a `chat`) never match, except with `is:chat`.
- **`is:` rules.** `hidden` and `active` look up the parent chain (hidden under a snoozed parent counts as hidden). `due` is `model.is_due`; `ready` is `views.ready`; `blocked` is `views.waiting_on_tasks` (own open blockers, active; the snoozed ones are `is:hidden`). `leaf` = no open, unarchived subtask.
- **`list:` and `tag:`** follow `in_list` / `has_tag` (a parent's counts). `list:inbox` = neither the task nor a parent has a list. `who:claude` and `who:housekeeper` can both match one task; `who:me` is neither.
- **Ranges.** `<I` means at most, `>I` means more than (strictly), for `due`, `done`, `created`, `est`, `every`. `est:<20` is 20 minutes or less. `due:<2w` is today+2w or earlier (overdue too); `due:>2w` is after that. `done:<7d` is the last 7 days; `done:>1m` is older than a month. A task with no value never matches a range, only `none`. `A..B` is inclusive, either end may be empty, both empty is not a range. `due:overdue` is before today and only exists for `due`.
- **Weekdays in ranges.** `sat` is the next Saturday counting today, everywhere. As the end of a range, a weekday is the first one on or after the start: on Tuesday `due:thu..sat` is this Thursday to this Saturday, and `due:mon..fri` is next Monday to next Friday (a "this week" chip should write explicit dates).
- **Day words** are `dates.parse_due`'s (without a time): `today`, `tomorrow`, `yesterday`, `+3d`, `sat`, `YYYY-MM-DD`, plus `-3d`. `done:` and `created:` compare the day part of the stored timestamp.
- **`every:`** `every:1m` is exactly the interval `1m` (the stored one, normalised: `4w` is not `1m`). Ranges compare days (d=1, w=7, m=30, y=365).
- **`under:`** resolves like `todo show` (an id, an exact title, then a unique fragment among unarchived tasks). Unknown or ambiguous matches nothing. `project:` is `list:` (UI 20, 2026-11-19): the derived list is the nearest own list in the chain, else the key of the deepest Pebble project at or above the nearest `assignee_cwd` (pebble.py's keys: the folder name, or parent-name when two share one), else none. A value with a `/` (`project:personal/magic-todo`) still compares the end of that folder path, as before.
- **`has:files`** is true for the ids in `Ctx.files` (the caller's set of tasks with attachments or deliverables); if the caller gives none, a task's `artifacts` count is used. `has:subtasks` is any unarchived subtask.
- **Text** (words, quoted phrases, `title:`) is a case-insensitive substring of the title (and notes for plain words). Search keeps its own ranking and fuzzy matching on top; the parser only supplies the terms.
- **API.** Python: `parse`, `Ctx(tasks, today, files=None)`, `matches`, `select`, `overrides_base`, `to_string`. TypeScript: `parse`, `new Ctx(tasks, today, files?)`, `matches`, `select`, `overridesBase`, `termsToString`. Terms are `{neg, key, values, raw}`; `raw` is the token as typed (for chips). Build one `Ctx` per request or render: it caches `ready`, `blocked`, ranges and `under:` lookups.

**What it leaves out, on purpose:** brackets and "or" between different keys. Every view below
is an "and" of terms, the parser stays about 150 lines in each language, and a term list maps
one-to-one onto chips.

Worked examples:

| Filter | Is |
|---|---|
| `list:house due:<2w` | the house in the next fortnight |
| `#fun is:ready` | something fun I can do now |
| `is:repeating every:>1m` | the quarterly and rarer upkeep |
| `done:<7d who:me` | what I did this week |
| `who:claude is:hidden` | what Claude is waiting to start |
| `under:"small trash cans"` | one job and its parts |
| `is:ready est:<20` | fits in twenty minutes (once chores have estimates) |

### 6.3 Where it applies

- **Every list screen takes a filter in `q`**: Everything, Today, Ready, Blocked, the calendar.  (Built 2026-11-17, MTD-d6gpcu: Today, Ready, Blocked take it; Search reads key terms as limits, `#tag` words stay Search words; `/` focuses the box.)
  A filter narrows the screen; it does not change its layout. Today filtered to `list:house` is
  still Important, Overdue, Due today, Next up.
- **Search** reads the same terms: key terms are hard limits, text words are ranked as now.
- **The address holds it**: `#/all?q=list%3Ahouse+%23fun`, `#/cal?v=week&d=2026-11-16&q=…`.
  Back, reload and a link sent to the phone all keep it. The old `?list=` and `?tag=` links are
  read as `q=list:…` and `q=#…`. The sidebar's list and tag links become plain filters.

### 6.4 The filter bar

- **One component on every screen.** Active terms show as chips with an ×, in a row that
  scrolls sideways. Each chip says how the term was read, so a typo is visible: `lst:house`
  shows as a text chip and "0 tasks", not as a silent empty list.
- **Phone: no typing needed.** The funnel opens a sheet built from real values: List (each
  list with its count), Tags, Who, When (Overdue · Today · This week · Two weeks · This month ·
  No date · a range), Repeats, Priority, Time (≤15m · ≤30m), and the raw text at the bottom,
  editable. Opened from a task it adds **Under this**.
- **Desktop: type it.** The box completes keys, then real values. `/` focuses it. The chips
  sit under it.
- Everything's five chips become terms: Repeating `is:repeating`, Claude `who:claude`,
  Responsibilities `-#fun`, Fun `#fun`, Show done `is:any`. One change: the Claude chip now
  means Claude's tasks only. Jobs handed back to Alex are on the Claude tab.

### 6.5 Saved views

(Built 2026-11-17, MTD-6q1y0i: `magictodo/savedviews.py`, `web2/src/components/Views.tsx`. Week and month layouts open the calendar (`#/cal`, MTD-8serzq, 2026-11-17; month shows the week until MTD-x7bq0h).)

A view is a name, a filter, a layout (`list`, `week` or `month`), a sort and whether it is
pinned.

- **Kept on the server** (table `saved_views`, exported to `data/views.json`, sent live like
  tasks), so the phone, the desktop, `todo` and the widgets share them.
- **Pinned views show** in the desktop sidebar as a Views section above the lists; on the phone
  as a chip row at the top of Everything; in the command palette, all of them.
- **Save** is in the filter sheet and the filter box: "Save as view…". Opening a view puts its
  name in the header; changing the filter offers "Update view".
- **Three are made on first run**, to be edited or removed: **This week** (`who:me`, week),
  **Upkeep ahead** (`#upkeep`, month) and **Did this week** (`done:<7d who:me`, list).
- **CLI:** `todo view list`, `todo view save NAME QUERY [--layout week] [--sort due] [--pin]`,
  `todo view rm NAME`, and `--view NAME` on `todo list` and `todo agenda`.

## 7. Server, CLI and voice

The app already holds every task (1,440, about 1.8 MB), works offline and writes optimistically.
So the app filters and lays out days itself. The server does the same for `todo`, voice and
widgets. The two are held together by shared case files, not by hope.

| Piece | Lives in | Why there |
|---|---|---|
| Filter parser and matcher | `magictodo/query.py` and `web2/src/lib/query.ts`, both tested from `tests/cases/query.json` | The app must filter at typing speed and offline; `todo` and voice need Python. One file of cases is the contract. |
| The day rule and projections | `magictodo/agenda.py` (uses `recur.py`) and `web2/src/data/agenda.ts`, both tested from `tests/cases/agenda.json` | A drag must redraw at once, projections included. |
| Completions per day | server only (`events` table), in `/api/agenda?done=1` | The app holds each task's last completion, not the earlier ones. Offline it falls back to those. |
| Saved views | server | Shared by every device. |
| Hiding follows the date | `ops.edit` | Every writer gets it. |

A third consumer (the Kotlin widgets, the watch) calls the server. It never gets its own parser.

Routes and their commands (parity, `tests/test_parity.py`):

| Route | Command | Body |
|---|---|---|
| `GET /api/tasks?q=` | `todo list --filter Q` (`-f`) | as now. `--list`, `--tag`, `--not-tag`, `--assigned` stay, as sugar for terms |
| `GET /api/agenda?from=&to=&q=&projected=&done=` | `todo agenda [--from DAY] [--to DAY] [-f Q] [--projected] [--done]` | `{today, from, to, overdue: [...], days: [{day, count, minutes, items: [{id, title, kind: due\|wake\|projected\|done, late_days, time, list, repeat}]}], speech}` |
| `GET /api/views`, `PUT` and `DELETE /api/views/{name}` | `todo view list\|save\|rm` | the views |

- `todo agenda` with no arguments is today through six days on. `--from thu --to thu` is one
  day. Days take the words `--due` takes.
- `speech` is one sentence for Home Assistant, like `/api/summary`'s: "Thursday: 6 things. Take
  bins to the curb, vacuum carpets and 4 more."
- **Voice.** "Move toilets to Saturday" needs nothing new (`todo edit --due`). "What's on
  Thursday" needs `todo agenda` plus a way for a spoken question to reach it; that is the open
  ticket MTD-9zek73 (magic-todo as Home Assistant agent tools), which should list `agenda`,
  `list --filter` and `edit --due` among its tools. No voice ticket is filed here.
- The `todo` skill (`~/.claude/skills/todo/SKILL.md`) gets the language table, so Claude sessions
  filter with it too.

## 8. Later

- **Google Calendar, read-only, behind the week.** Worth trying, late. The use is real: when
  moving a chore, see that Thursday has a dentist and Saturday is free. Events show as dim
  lines at the top of a day, never editable. The cheapest way in is the calendar's "secret
  address in iCal format", read once from Calendar's settings in the logged-in Chrome (it
  changes nothing in his account), kept in `~/.config/magic-todo/`, fetched by the server every
  15 minutes. The ticket starts by counting his events in the next four weeks and closes as not
  worth it if there are fewer than five.
  **Built 2026-11-19 (MTD-28uk08):** 22 events in the four weeks from 2026-11-19, so built;
  `GET /api/calendar` (not `/api/events`, which is the SSE stream), README "Calendar events".
- **Time of day.** The model takes `due` with a time and the calendar sorts and shows it. An
  hour grid waits until he has timed tasks or the event overlay proves useful.
- **Widgets, shortcuts and the watch.** `/api/glance?view=NAME` returns a saved view in the
  glance shape. The Today widget can then be set to any view; pinned views become app shortcuts
  (long-press the icon); the watch list can show This week.
  *Built 2026-11-19 (MTD-zo3sri).* Decisions: `?view=` returns the plain glance plus `view`, with
  `due` replaced by the view's rows (built-in Today keeps the plain glance). A week or month view on
  a glance means overdue plus the next 6 or 30 days, undated left out; a list view keeps its sort
  and section caps. A view widget leaves out the Claude needs-you rows (they stay on Today). The
  widget's view is chosen by reconfiguring it (optional, so a new widget is Today). Launchers
  show four shortcuts, manifest ones first but at least two dynamic, so Add task and Claude job
  stay static and the first pinned view, Needs you, the other pinned views and Today are
  dynamic in that order (Needs you moved from static on 2026-11-27, todo 3vcr: Nova dropped it). The watch gets
  This week from the plain glance's `week` field, below Due, not counted in the due number.
- **Minutes per day.** Once the chores have estimates (ticket 12) and a month of ticks, a bar
  in minutes and a Spread that balances minutes become possible. Not before: section 1.
- **Rhythm.** For a list that repeats from completion, the telling picture is one row per chore,
  not one cell per day: twelve weeks back and twelve ahead, a tick where it was done, a hollow
  mark where it is projected, and "every 3w · really every 4w" from the measured gaps. It can
  then offer to set the interval to what he does. It needs about two months of events
  (January 2027). Last ticket.
- **Is it used?** The app counts screen views (`todo metrics app`). Two weeks after the week
  view ships, read them and decide whether month, Spread and the overlay earn their sessions.

## 9. How this gets built and checked

- The standard is design-v3 section 7: Playwright tests, real screenshots at 412x915, 800x1280
  and 1440x900 of every screen touched, looked at before closing; `ZZ test …` tasks only, in a
  temp data dir; rebuild and commit `web2/dist/`. Web tickets are chained, one at a time.
- Every case in `tests/cases/*.json` runs in both pytest and the node tests
  (`node --experimental-strip-types --test web2/tests/`). A term or rule without a case in that
  file is not done.
- Calendar shots are taken with `MAGICTODO_TODAY` fixed, so they don't change with the date.

## 10. Not doing, and why

- **A seven-column grid on the phone.** 50 px a column. The agenda with a strip says the same.
- **Free drag on the phone.** The list scrolls under the finger. Tap a day instead.
- **An hour grid or time blocking.** 0 of 34 dated tasks have a time.
- **A minutes budget or capacity line per day.** No chore has a number, and 7 ticks in a week
  is no basis for a capacity. A made-up bar would be read as fact.
- **A `project` field.** Three things already mean project (6.1).
- **Brackets and general "or" in the filter.** Not needed by any view here; costs a real parser
  in two languages.
- **Filtering on the server for the app.** A round trip per keystroke, and no calendar offline.
- **An ICS feed, or writing chores into Google Calendar.** Google fetches subscribed feeds from
  its own servers, so the feed would have to be on the public internet (Funnel: needs Alex,
  and it publishes task titles), and it refreshes on Google's timetable, not ours, while a
  completion-based list changes with every tick. Two-way sync is the same problem twice.
- **Storing future occurrences.** They are computed. Stored, each late tick would have to
  rewrite them.
- **Dragging a projection.** Move the real task; its projections follow.
- **Claude's steps on the calendar.** 1,119 in a week.
- **Automatic rescheduling.** Spread is a button. Nothing moves Alex's dates unasked.
- **A plain-English filter box in the app** ("house stuff due soon"). That is a `claude -p` call
  per search. Voice already goes through Claude, which can write the filter.
- **A setting for the first day of the week.** One user; Monday.

## 11. Tickets, in the order to build them

Filed 2026-11-16 as Pebble epic MTD-gj8msk (children MTD-seqgtt … MTD-90gsio, chained with
blockers in this order; 16 is a `Watch:` ticket). Web tickets (4, 5, 6, 8, 9, 10, 11, 13) are chained because each rebuilds the
committed `web2/dist/`. 1 to 3 and 7 are server-only and can go first or beside them.
There is no `Ask Alex:` ticket: nothing here needs his hands or a decision from him.

- **1. Filter language: one parser in Python and TypeScript, one case file** — `magictodo/query.py`
  (parse to terms, match one task) and `web2/src/lib/query.ts`, both run against
  `tests/cases/query.json` from `tests/test_query.py` and `web2/tests/query.test.ts`. Read
  section 6.2, `magictodo/views.py` (`select`, `in_list`, `has_tag`, `ready`), `magictodo/model.py`
  (the `is_*` rules), `magictodo/dates.py` (`parse_due`), `web2/src/data/selectors.ts`,
  `web2/src/data/search.ts`. Done means: every term and range form in 6.2 has at least two cases,
  both suites pass on the same file, and no screen uses it yet. (P1)
- **2. `todo list --filter` and `GET /api/tasks?q=`** — `views.select` takes a query; the old flags
  become sugar for terms; parity row; README; the language table in
  `~/.claude/skills/todo/SKILL.md`. Read `magictodo/views.py`, `magictodo/cli.py`,
  `magictodo/server.py`, `docs/cli-parity.md`, `tests/test_parity.py`. Done means:
  `todo list -f 'list:house due:<2w'` and the route return the same ids as the case file expects,
  and every old flag still passes its tests. (P1)
- **3. Moving a due date moves the hiding with it** — the rule in section 5, in `ops.edit`, plus
  the `from: due` rule exposed as one shared function the app can call the same way. Start by
  reproducing it: a resting chore, `todo edit --due` to an earlier day, is it still hidden? Read
  `magictodo/ops.py` (`edit`, `complete`, `snooze`), `magictodo/recur.py`, `tests/test_core.py`.
  Done means: tests for resting moved earlier and later, snoozed moved earlier, a never-hidden
  task (unchanged), and an edit that sets both fields (unchanged). (P1, small)
- **4. Filter bar on Everything, filter in the address** — `q` in the hash, chips both ways, the
  phone sheet from real values, the desktop box with completion; Everything's five chips become
  terms; `?list=` and `?tag=` read as `q`; sidebar links emit `q`. Read section 6.3 and 6.4,
  `web2/src/screens/Everything.tsx`, `web2/src/lib/router.ts`, `web2/src/components/Nav.tsx`,
  `web2/README.md`. New `web2/src/components/FilterBar.tsx`. Done means: reload and Back keep
  the filter, a mistyped key shows as text with "0 tasks", shots at the three sizes. (P1)
- **5. The same bar on Today, Ready, Blocked and Search** — a filter narrows each screen's own
  layout; Search treats key terms as limits. Read `web2/src/screens/Today.tsx`, `Ready.tsx`,
  `Blocked.tsx`, `Search.tsx`, `web2/src/data/search.ts`. Done means: `#/today?q=list:house`
  shows Today's sections for the house only, and `#fun` in Search still finds what it found. (P2)
- **6. Saved views** — table `saved_views`, export to `data/views.json`, `GET/PUT/DELETE
  /api/views`, `todo view list|save|rm`, `--view` on `todo list`, live update, the Views section
  in the sidebar, the chip row on the phone's Everything, palette entries, the three first-run
  views. Read section 6.5, `magictodo/store.py`, `magictodo/actions.py`, `magictodo/server.py`,
  `tests/test_parity.py`, `web2/src/components/Nav.tsx`, `web2/src/components/CommandPalette.tsx`.
  Done means: a view saved on the desktop appears on the phone without a reload and in
  `todo view list`; parity test passes. (P2)
- **7. `todo agenda` and `GET /api/agenda`: the day rule on the server** — `magictodo/agenda.py`
  with the section 3 rule (due, snoozed, wake, overdue, subtasks, Claude counts), completions per
  day from the events table, the `speech` line, `--view`; `tests/cases/agenda.json`. Projections
  come in ticket 11. Read sections 3 and 7, `magictodo/views.py` (`alexs_due`, `summary`,
  `glance`), `magictodo/store.py` (events), `docs/cli-parity.md`. Done means: with
  `MAGICTODO_TODAY` fixed, `todo agenda --json` matches the case file; parity row; README. (P2)
- **8. Phone week: the agenda** — screen `cal`, `web2/src/data/agenda.ts` passing
  `tests/cases/agenda.json`, the strip, day sections, the Overdue tray, the Claude line,
  past days from `/api/agenda?done=1`, and the ways in (Today's header, the `⋯` menu,
  Everything's List · Week · Month). Also used below 980 px on the tablet. Read section 4.1 and
  4.5, `web2/src/screens/Today.tsx`, `web2/src/data/selectors.ts` (`todayGroups`),
  `web2/src/components/TaskRow.tsx`, `web2/src/lib/router.ts`. Done means: shots at 412x915 and
  800x1280 on a fixed date show a week with an empty day, an overdue tray and a past day. (P2)
- **9. Phone: move to a day** — the long-press sheet's Move to… with seven day cells, and
  Select then tap a day in the strip; `from: due` tasks follow ticket 3's rule. Read section 5,
  `web2/src/components/RowSheet.tsx`, `Snooze.tsx`, `touch.tsx`, `web2/src/data/outbox.ts`. Done
  means: a Playwright test at 412x915 moves one task by the sheet and three by Select, offline
  too, and each move is in History with an undo. (P2)
- **10. Wide week: seven columns, drag to a day** — the grid at 980 px and wider, chips, the
  Overdue and No date tray, `+` in a day header, task as a dialog, `DragLayer` day targets, and
  Today's WeekStrip made live on the section 3 rule. Read section 4.3,
  `web2/src/components/DragLayer.tsx`, `web2/src/screens/Today.tsx` (`WeekStrip`),
  `web2/src/lib/media.ts`. Done means: a Playwright test at 1440x900 drags an overdue chip to
  Saturday, an undated task onto a day and two selected chips at once; shots at 1280x800 and
  1440x900. (P2)
- **11. Month, with projected repeats** — `recur.occurrences(task, from, to, today)`, projections
  in `agenda.py` and `agenda.ts` with cases, `todo agenda --projected`, the phone month (grid
  over a day's list) and the wide month. Read sections 3, 4.2 and 4.4, `magictodo/recur.py`,
  `magictodo/dates.py` (`add_interval`). Done means: cases for 1w, 3w, 1m at a month end, an
  overdue chore and the `from: due` task; ticking a chore in a test moves its projections;
  shots at the three sizes. (P2)
- **12. Estimates on the 29 repeating chores** — Claude sets `--estimate` on each with the
  `estimating-task-time` skill and writes the list to `docs/` (as the fun and importance
  backfills did). Read `docs/timing.md`, `docs/chores.md`. Done means: every repeating chore
  has an estimate, and week day headers show minutes for Alex's days. (P3)
- **13. Spread the overdue pile** — the button and the rule in section 5, each move its own
  History entry. Read section 5, `web2/src/data/agenda.ts`. Done means: on a fixture with 8
  overdue chores no day in the next seven ends up more than one above another, and undoing
  each move restores the tray. (P3)
- **14. Views on the widget, app shortcuts and the watch** — `GET /api/glance?view=NAME`
  (`todo glance --view`), a view picker on the Today widget, pinned views as app shortcuts,
  This week on the watch list. Read section 8, `docs/design-v3-phone-watch.md` sections 4 and
  5, `android/`, `magictodo/views.py` (`glance`), `tests/test_glance.py`. Done means: the
  emulator widget shows a chosen view; device steps that need the phone or watch on adb are
  left as a `Watch:` ticket, as design-v3 section 7 says. (P3) *Done 2026-11-19, section 8.*
- **15. Google Calendar events behind the week, read-only** — section 8. First count his events
  in the next four weeks; under five, close as not worth it with the count. Otherwise: the
  secret iCal address in `~/.config/magic-todo/` (chmod 600), a 15-minute fetch, `GET
  /api/events?from=&to=` with `todo agenda --events`, dim lines in the week. If getting the
  address needs anything changed in his Google account, stop and file an `Ask Alex:`. Read
  `~/.claude/skills/drive-chrome/SKILL.md`. Done means: next week's events show in the wide
  week and the phone agenda, and a dead feed shows nothing and logs once. (P3)
- **16. Is the calendar used? (two weeks after ticket 10 closes)** — read `todo metrics app` for
  the `cal` screen and the saved views. Done means: a comment with the counts and a decision on
  an hour grid, a minutes bar and whether 13 to 15 are still worth doing. (P3)
- **17. Later: Rhythm, one row per chore (not before 2027-01-15)** — section 8. Read
  `magictodo/timing.py` (how samples are rebuilt from events), `web2/src/screens/History.tsx`.
  Done means: `is:repeating` has a Rhythm layout showing done and projected marks and the
  measured gap per chore, at the three sizes. (P4)

Why this order: 1 to 3 are small, server-side and make the language real for Claude and the
CLI before any screen exists. 4 puts it where Alex already filters. 6 turns filters into
places. 7 gives voice and the CLI a calendar before the app has one, and fixes the rule the
screens then copy. 8 and 9 are the phone, the main screen. 10 is the drag he would expect on
the desktop. 11 is last of the core because the month is empty without projections. 12 to 17
each depend on the week view being used.

## 12. Not verified, and the risks

- **The hiding bug was reproduced 2026-11-17 (MTD-kmy9gb)** and fixed in `ops.edit` (`recur.hiding_after_move`, mirrored in `web2/src/lib/hiding.ts`).
- **Projections are the best case.** From completion, each late tick moves every later one.
  They are drawn hollow and labelled; they may still be read as promises.
- **Built 2026-11-17 (MTD-x7bq0h):** the month and projections (`recur.occurrences`, `agenda.occurrences` in TS); shots `docs/design-v2/cal-month-*.png`. A `from: completion` chain clamps at a month end and goes on from the clamped day (Jan 31, Feb 28, Mar 28), as ticking each in turn would. A `from: due` series keeps its anchor (no drift). Overdue ones are projected from today.
- **Two parsers can drift.** The shared case file is the only guard. A term added in one
  language without a case is the way it fails.
- **The `from: due` drop rule is for one task.** It has not been thought through for a monthly
  repeat anchored at a month end.
- **Sizes are arithmetic, not renders**: the 50 px phone cell, the 140 px column, the 140 px of
  header, strip and filter row. The first screenshots may move them.
- **Select then tap a day is not prototyped.** With the bulk bar, the strip and the filter row
  all showing, the top of the phone may be crowded.
- **Filtering 1,440 tasks per keystroke is not timed.** Everything already filters all of them
  per keystroke, so it is expected to be fine.
- **The past is one week deep.** The event log starts 2026-11-09. Earlier days show nothing.
- **`under:"title words"` can be ambiguous.** It fails the way `todo show` does (it names the
  matches). The app always writes ids.
- **"What's on Thursday" by voice is not designed here.** It waits on MTD-9zek73. Google's
  "activate …" scripts take no day.
- **Chore estimates from Claude are guesses** until Alex times a few (ticket 12).
- **How Google fetches and refreshes ICS feeds is from memory of its documentation**, not tested
  here. It only matters if the ICS decision is revisited.
- **Whether Alex keeps enough in Google Calendar for an overlay is unknown.** Ticket 15 counts
  first.
- **Monday-first months and a week that starts today** are taste calls. So is leaving the
  housekeeper off by default.
