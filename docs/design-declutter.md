# Declutter: the main page, hideable panels, one Find, and what comes next

Written 2026-11-19 for todo task 5x7h. Alex, in chat b9w0:

> i hate our ui. we did a big ticket redesigning it and it's barely different.

He also said: too many buttons for one thing; busy, hard to find what he wants; if one list can be
filtered, all should be; Claude's output in tasks and tickets is too raw, and he wants the main
accomplishments at a glance; he wants a markdown viewer built in; side panels should hide. The main
page bothers him most. "you make all the choices".

Section 4 is **built** (shipped in 5x7h). Sections 5 to 7 are filed as tickets under epic
**MTD-pfzhs0**.

## 1. Why the last redesign felt like nothing

Epic MTD-08toew (`docs/design-ground-up-ui.md`) rebuilt the internals. Screens became view records,
every list got the same query language, there was one verb table, and one find line. That was
deliberate: it kept the screens looking the same so nothing would break. So it changed
how the app works and almost nothing that Alex sees. Each feature added since then also got
its own visible control. Seen on the desktop Today page before this change (screenshot below):

- **Three ways to find.** The sidebar Find box, the page's find line (always open, with its own
  "Find" chip), and `/` / Ctrl+K.
- **Seventeen places in the sidebar**, all equally loud: 10 shipped pins, 3 of Alex's own, then
  Lists, Projects, Settings, Report a bug, a quota meter with two lines of text, "Activity
  dashboard", and the connection status as text ("Live, 127.0.0.1:34037").
- **Today's header had six things**: Sort, "5 due", a "4 this week" link (the week strip below
  already says this), "Chat with Claude" (Chats and Claude already have it), plus the find line.
- **A pace card** ("Ahead of pace … for your information only") took a full row on the most-used
  page to say that nothing needed doing.
- **Every filter chip was always visible** on Tasks, both on the phone (a scrolling chip row under the
  header) and on the desktop.
- **Panels could not be hidden.** The sidebar and the detail pane only resized.

Nothing is wrong on its own. The problem is that everything is shown at the same volume, all the
time. This job therefore subtracts things and sets a hierarchy. It does not add plumbing.

## 2. What the AI apps do (looked at 2026-11-19)

Looked at in the logged-in automation Chrome at phone and desktop widths. Gemini was logged in.
claude.ai stopped at its login (hCaptcha) and ChatGPT was logged out, so those two are judged from
their logged-out shells. Screenshots are in `design-declutter/research/`.

- **Gemini, desktop, defaults to an icon rail** (78 px). Opened, the sidebar has 5 primary entries, then
  "More", then folding sections (Notebooks, All). Search is a magnifier in the sidebar header, not a
  box. ![](design-declutter/research/gemini-desktop-home.png)
  ![](design-declutter/research/gemini-desktop-sidebar.png)
- **One input with a "+".** Upload, Drive and the create tools fold behind "+". On the phone the bar is
  just "+", text and mic. ![](design-declutter/research/gemini-desktop-tools-menu.png)
- **Headers have at most three controls.** On the desktop: logo and ⋮. On the phone: menu, title ⌄,
  new chat, ⋮. ![](design-declutter/research/gemini-phone-home.png)
- **Answers lead with one sentence, then bold-labelled bullets.** A long prompt from the user is
  collapsed behind a chevron. ![](design-declutter/research/gemini-desktop-conversation.png)
- **ChatGPT and Claude (logged out):** a sidebar of about 7 entries with its own collapse button, and one
  pill input with "+" and mic. ![](design-declutter/research/chatgpt-desktop-home-loggedout.png)
  ![](design-declutter/research/claude-desktop-home-loggedout.png)

All three use the same shape: a few places, everything else one fold away, one input, a quiet header,
a summary first.

## 3. What the writing says (and the principles we take from it)

Sources read:

1. Nielsen, [Progressive Disclosure](https://www.nngroup.com/articles/progressive-disclosure/)
   (NN/g).
2. Pernice & Budiu, [Hamburger Menus and Hidden Navigation Hurt UX
   Metrics](https://www.nngroup.com/articles/hamburger-menus/) (NN/g).
3. Budiu, [Mobile Navigation Patterns](https://www.nngroup.com/articles/mobile-navigation-patterns/)
   (NN/g).
4. Krause, [Consistency and Standards](https://www.nngroup.com/articles/consistency-and-standards/)
   (NN/g).
5. Gordon, [Visual Hierarchy in UX](https://www.nngroup.com/articles/visual-hierarchy-ux-definition/)
   (NN/g).
6. Linear, [How we redesigned the Linear UI, part II](https://linear.app/now/how-we-redesigned-the-linear-ui).
7. Microsoft Research, [Guidelines for Human-AI
   Interaction](https://www.microsoft.com/en-us/research/articles/guidelines-for-human-ai-interaction-eighteen-best-practices-for-human-centered-ai-design/).
8. [The Shape of AI](https://www.shapeof.ai/), a pattern library.
9. Yocco, [Designing for Agentic AI](https://smashingmagazine.com/2026/02/designing-agentic-ai-practical-ux-patterns/)
   (Smashing).
10. Nielsen, [Slow AI: Designing User Control for Long Tasks](https://jakobnielsenphd.substack.com/p/slow-ai).
11. Wroblewski, [Agent Management Interface Patterns](https://www.goodreads.com/author_blog_posts/25825518-agent-management-interface-patterns).
12. Crosley, [an analysis of Things](https://blakecrosley.com/guides/design/things).
13. Adobe XD Ideas, [behind Todoist's redesign](https://xd.adobe.com/ideas/perspectives/interviews/reimagining-an-app-from-the-ground-up-behind-the-scenes-of-todoists-redesign).

The principles:

- **P1. Show the frequent things; put the rest behind one fold, never two** [1]. More than two levels
  of disclosure tests badly, and so does offering several routes to the same secondary option [1].
  That is the case against having three Finds.
- **P2. Don't hide navigation on the desktop. On the phone, show at most 4 or 5 top places** [2, 3].
  Hidden navigation loses about 20% of discoverability [2]. So the sidebar stays open by default:
  folding it is Alex's choice, not ours. The phone bar keeps its 4 pins.
- **P3. The same control in the same place on every screen** [4]. If one list has Find, Filter and
  Sort, every list has them, in the same spot.
- **P4. Hierarchy through contrast**: at most about 3 sizes, 3 contrasts and 2 big elements, and
  saturated colour only for what matters most [5, 6, 12]. Linear's redesign made the navigation denser
  and quieter [6].
- **P5. AI work: summary first, steps on demand. Status always visible, blockers named, stop and reply
  in a fixed place** [7 G4, G11, G17; 8; 9; 10]. Nielsen's long-task advice [10] fits Claude jobs
  exactly. Keep conceptual breadcrumbs separate from the logs. Put a reminder card on top of results
  (what was asked, the approach, what was produced). Mark partial results. Tier the notifications.
  Offer a dashboard to pull from, with a traffic light.
- **P6. Separate "needs me" from "everything"** [10, 11]. The jobs strip already does this; keep it the
  only Claude card on Today.
- **P7. Change incrementally.** Todoist folded tabs into a menu, cut clutter, and hurt navigation [13].
  So nothing here is removed: every control moved to a place written down in section 4.3, and the
  sidebar's first five are pins Alex can reorder.

## 4. Built: the main page and hideable panels

### 4.1 Before and after

Desktop, Today:

| Before | After |
|---|---|
| ![](design-declutter/before-today-desktop.png) | ![](design-declutter/after-today-desktop.png) |

Phone, Today:

| Before | After |
|---|---|
| ![](design-declutter/before-today-phone.png) | ![](design-declutter/after-today-phone.png) |

Tasks (everything), desktop and phone:

| Before | After |
|---|---|
| ![](design-declutter/before-everything-desktop.png) | ![](design-declutter/after-everything-desktop.png) |
| ![](design-declutter/before-everything-phone.png) | ![](design-declutter/after-everything-phone.png) |

New on the desktop: the More fold open, the folded sidebar, a hidden detail pane, and the Filter sheet:

| More open | Sidebar folded (`[`) |
|---|---|
| ![](design-declutter/after-sidebar-more-desktop.png) | ![](design-declutter/after-sidebar-folded-desktop.png) |

| Detail pane hidden (`]`) | Filter sheet |
|---|---|
| ![](design-declutter/after-detail-hidden-desktop.png) | ![](design-declutter/after-filter-sheet-desktop.png) |

### 4.2 The rules the build follows

- **One Find.** Each list's header has a Find button: an icon on the phone, a "Find /" pill on wider
  screens. `/` opens it anywhere. Ctrl+K is still the command palette. The find line stays hidden until
  Find is opened, a query is typed, or a wide search is on. Escape on an empty line closes it.
- **Filters hidden until opened.** Filter is a header button beside Find. It is lit and shows a count
  while terms are on. It opens the same Filter sheet on every layout: from the bottom on the phone, from the right on the
  tablet and desktop. The sheet holds the real values, plus "Show as" (a view's saved chips, such as
  Fun and Responsibilities) and "Quick" (the quick toggles). The chip row under a header shows only
  what is on: active terms, quick toggles that are on, a non-default sort on the phone, and the count.
- **Every list gets the same header:** title, then Sort, Find, Filter and "⋯" (Refresh, Gestures/Keys,
  Report a bug). The screen's FilterBar registers itself with the header, through `filterHere` /
  `openFilter` in `ui-state.tsx`, so Filter appears exactly where a list can be filtered. Since MTD-i3hy0d (4.5), Projects, Chats and the System ticket list
  have it too; only Settings, which is not a list, leaves Find off.
- **Sidebar: 5 primary places plus Projects**, then three folds:
  - **More** (closed; opens by itself while one of its places is on screen).
  - **Lists** (open).
  - **Tags** (closed).
  The primary five are simply the first five pins (`PRIMARY_PINS` in `web2/src/lib/pinlist.ts`), so
  Alex decides what is primary by reordering pins. The tablet rail shows the same five, plus "More:
  every place". The footer is one row: Settings, a Report-bug icon, and the connection dot. The quota
  meter appears only when quota is alarming (`quotaAlarm`); otherwise it lives on Claude.
- **Hideable sidebar.** The button in the sidebar header, or `[`, folds the sidebar to a 56 px icon
  rail (pins with their badges, Projects, More, Settings, the dot). The same button or key brings it
  back. It is open by default (P2). Since 2026-11-25 the fold is synced per layout class (`pane:sidebar` in
  `ref_state`, scope `desktop`; docs/design-panes.md F2); before that it was per device, `mtd.pref.side.folded`.
- **Hideable detail pane.** The round button on the pane's edge, or `]`, hides the open task's or pane's
  detail and leaves a 40 px strip to bring it back. This is remembered for that item
  (`mtd.pref.detail.hidden`), so opening a different task shows the pane again.

### 4.3 What moved where (nothing removed)

| Was | Now |
|---|---|
| Sidebar Find box | the page's Find button, `/` |
| The always-open find line and its "Find" chip | hidden until Find or `/` |
| Pins 6 and later (Ready, Blocked, Recently added, Files, This week, …) | sidebar **More**, tablet "More: every place", phone Browse, `g` chords |
| History (when not pinned), Activity dashboard | sidebar **More** |
| Lists, Tags | sidebar folds (Lists open, Tags closed) |
| Projects (bottom group) | primary, under the five pins |
| Quota meter in the sidebar | shown only on alarm; always on Claude's System line |
| "Live, 127.0.0.1:…" text | the connection dot's tooltip |
| Report a bug (sidebar link) | footer icon, and every header's ⋯ menu |
| Today's "4 this week" link | the week strip right below it; the count reads "N due" in the subtitle |
| Today's "Chat with Claude" | Chats and Claude headers, Shift+C, any task's chat |
| "Ahead of pace" card on Today | Claude's System line (`pace-line`); the paused and problem cards still show on Today |
| Tasks' chip rows (quick toggles, Fun/Responsibilities) | Filter sheet: "Quick" and "Show as"; chips that are on still show |
| Phone "Find / Filter" chip row | header Find and Filter icons |
| Calendar's layout switch | unchanged: it stays visible, since it is how the page is read |

New keys: `[` folds the sidebar and `]` hides the detail pane. Both are listed under "Move around" in
the keys sheet.

Code: `web2/src/components/Nav.tsx` (Sidebar, FoldedSidebar, Rail), `App.tsx` (pane hiding),
`components/FilterBar.tsx`, `screens/ScreenHeader.tsx`, `lib/prefs.ts`, `keyboard.ts`, `keymap.ts`,
`ui-state.tsx`. The tests in `tests/test_web.py` were updated to open Find and Filter first.

### 4.4 Phone and tablet (MTD-7ln4cv, 2026-11-19)

- **Browse is the phone's sidebar.** Opened from a screen's title (or a pull down), it lists places in the
  desktop sidebar's order: the first five pins and Projects ("Places"), then the folds **More** (pins 6
  and later, the unpinned views, History, the Activity dashboard), **Lists** and **Tags**, then the system
  rows (Settings, Commands, Report a bug, Gestures and keys). The folds share the sidebar's prefs
  (`mtd.pref.side.more`, `.lists`, `.tags`): Lists open, More and Tags closed by default, and More opens by
  itself while one of its places is on screen. Typing opens every fold, so the line still finds any place,
  list or tag. Pins keep their numbers, unpin buttons, drag-to-reorder and the "on the bar above" line.
- **The tablet rail can hide.** Its top button (where the app mark was) or `[` hides it; a 40 px strip
  with a "show" button brings it back, with a dot while Claude needs Alex or has unread results. It is
  remembered as the desktop's folded sidebar is: `pane:sidebar` in `ref_state`, scope `tablet` (F2 of
  docs/design-panes.md; per device in `mtd.pref.side.folded` before 2026-11-25).
- **Sort folds into Filter on the phone.** With Sort, Find, Filter and the menu, the header's four icons
  cut the title to "Claude 1 needs yo…". So on the phone, where a screen has a Filter, Sort is the first
  group of the Filter sheet (chips; tap the chosen one again to flip it), and a sort other than the
  screen's own still shows as the chip with an × under the header. Screens with a sort but no filter keep
  the Sort icon. Tablet and desktop are unchanged.

| Browse, phone | Browse, More open | Tablet rail hidden |
|---|---|---|
| ![](design-declutter/after-browse-phone.png) | ![](design-declutter/after-browse-more-phone.png) | ![](design-declutter/after-rail-hidden-tablet.png) |

Code: `components/Browse.tsx` (BrowseFold), `components/Nav.tsx` (Rail, RailStrip), `App.tsx`,
`keyboard.ts`, `screens/ScreenHeader.tsx` (foldSort), `components/SortMenu.tsx` (SortChips),
`components/FilterBar.tsx` (the sheet's Sort group), `ui-state.tsx` (`sortHere`). Test:
`test_browse_mirrors_the_sidebar_and_the_tablet_rail_hides`.

### 4.5 The same header on Projects, Chats and the ticket list (MTD-i3hy0d, 2026-11-19)

P3 said that if one list filters, all do. Projects, Chats and the System page's Pebble ticket list now
read `q` through the same `FilterBar` as every task list. So the header's Sort, Find and Filter work
there too, and so do `/`, the address's `q=` and Enter for the first row. The terms come from the item
engine (`lib/items.ts`), the same engine History, Files and the Claude lists use:

| List | Words match | Terms | Filter sheet "Quick" | Sort |
|---|---|---|---|---|
| Projects | folder, why it's worked, job titles, waiting tickets | `is:running` (a job runs), `is:queued`, `is:blocked` (tickets wait on Alex or a date), `is:open` (the backlog works it), `project:` | Running, Queued, Blocked, Not worked | Activity, Name, ETA, Tickets left, Recently active (its own menu in the Sort slot) |
| Chats | the local, server and Claude chat search, as before | `is:archived`, `is:any` (archived too), `is:open`, `project:`, `created:` | Archived, Archived too | Latest message (default), Created, Modified, Title |
| System tickets | project, id, title (fuzzy), description (substrings), as before | `is:running` (in progress), `is:blocked`, `p:high\|low\|none` (P0-1, P3-4, P2), `project:`; `-` negates any of them | In progress, Not started, Blocked, Important | In progress then priority (default), Priority, Created, Modified, Title; within each project |

Decisions:
- **The find line hides until opened** on all three, as on every list. Chats' Claude-mode sparkles
  live in that line, so they show once Find is open, or while `q` or Claude mode is on.
- **Item lists get a short Filter sheet:** Sort (phone), Show as, Quick and Under this. The task groups
  (List, Tags, Who, When, Repeats, Priority, Time, Show) would find nothing there, so `FilterBar items`
  leaves them out. The typed line takes any term.
- **Words and terms split.** On Chats and tickets, positive words (and a `/regex/`) go to the existing
  search, which is fuzzy, ranked and reaches Claude. Every other term goes to `matchItem`. So
  `walrus is:archived` searches the archived chats for walrus.
- **Projects keeps its own sort menu**, because its orders (Activity, ETA) are not a field. It sits in
  the header's Sort slot (`ScreenHeader sortMenu`, `ChoiceSortMenu`) instead of in the body. On the
  phone it stays an icon; the ones with a field sort fold into the Filter sheet (4.4).

Code: `lib/items.ts` (kinds project and chat; `p:`, `is:running|queued|blocked|archived`), `lib/ticketfind.ts`
(`filterTickets`, `sortTickets`), `components/FilterBar.tsx` (`items`, `onOpen`, `ownLine`),
`components/SortMenu.tsx` (`ChoiceSortMenu`), `screens/ScreenHeader.tsx` (`sortMenu`), `screens/Projects.tsx`,
`screens/Chat.tsx`, `components/Pebble.tsx`, `screens/Claude.tsx`. Tests: `web2/tests/items.test.ts`,
`ticketfind.test.ts`, `test_same_list_header_on_projects_chats_and_tickets` in `tests/test_web.py`.

### 4.6 Time and files beside the conversation (todo tr0s, 2026-11-27)

Alex: the time estimates especially, and the files, got in the way of what he opens a task for (his latest
message, the progress); "move to a side panel and keep main view as the human readable key progress".
Calls made:

- The task page's **files** and **history** parts (Time with its estimate chips, Took, the run's model, cost and
  folder, the History rhythm, Created and the id) are side parts (`SIDE` in `screens/TaskPage.tsx`,
  `Frame`'s `side` in `components/Frame.tsx`), for chores and Claude's tasks alike. Chats and Pebble tickets
  are unchanged.
- When the frame itself is at least 800 px wide (a page on a tablet or wide window, a widened or full-screen
  pane) they sit in a column on the right that stays in view (`data-side=column`). Narrower (the phone, the
  desktop's default pane) they fold under one **Time and files** row at the foot, closed until opened; the
  open state is remembered on the device (`useSideFold`, `mtd.pref.detail.side`). The width is the frame's,
  measured, not the window's, so the same desktop shows the column once the pane is dragged wider.
- Properties stay in the main column: they are one row of chips and are how a chore is edited.
- The conversation's status line no longer repeats the model, start time, cost and folder while Claude works:
  just the pill and clock, why it waits, and Stop. Those live in the side part.
- The composer's own attach buttons cover adding files, so nothing that adds a file is lost from view.

Tests: `open_side()` in `tests/test_web.py` opens the fold (or the rail) where a test reaches into files or history.

**A pane like the others** (Alex's follow-up: "side pane should as always be colapsible/poppable/etc."; code in
`components/SidePanel.tsx`, test `test_side_panel_collapses_pops_and_goes_full`):

- **Collapse.** The column has a header (Time and files, "...", and a collapse button). Collapsed it is a thin
  rail on the right (`data-side=rail`) and the main column takes the width; the rail's button brings it back.
  The state is the ref `pane:info` hidden in `ref_state` with scope = the layout class, like the sidebar (F2),
  so it holds on every desktop-sized window and does not touch the tablet's. On a narrow detail the fold is
  its collapse (as before).
- **Key `i`** hides or shows it: the column's collapse, or the fold. In the `?` sheet beside `[`, `]` and `\`.
- **"..."** (on the column header and on the fold's row; opening it does not open or close the fold):
  Full screen, Pop out (desktop and tablet browsers, not inside a pop-out) and Copy link. They show the panel
  alone: `?only=info` with the solo layout (`?full=1` or a pop-out window) draws "Time and files for
  <task>" and those parts, with no composer. Pop out reuses one window for every task's panel
  (`popName(layout, "pane:info")`) at its remembered size. Leaving full screen (Esc, the exit button) brings
  the whole page back and drops the stray `only`. The permalink keeps `only` (`RefRoute` in `App.tsx`);
  `CHROME_TITLES` in `magictodo/refs.py` names `pane:info` "Time and files" for the Hidden screen.
- Hide of the panel's own parts stays the per-part "..." (F1), as on every frame.
- The column is `minmax(300px, 36%)`, and a file row in a container under 20rem tightens (smaller thumbnail,
  narrower buttons, no trailing open icon) so the file name stays readable beside the buttons.

### 4.7 Claude's commentary folds away (todo tr0s, 2026-11-27)

Alex, on a job's conversation: "i also just have too much detail. i don't need 'Now TaskPage' etc. I'm fine having
very few updates in the task, as long as I can drill in. human readability/skimmability is much better than having
lots of info default visible." Calls made:

- In a Claude task's transcript (not a chat: there the messages are the conversation), a plain message of Claude's
  after which it went on working in the same run and turn is **commentary**. Commentary and the work folds around
  it collapse into one line per stretch, "Worked: 37 steps, 9 updates" with the time of the last update
  (`skimRows` in `data/transcript.ts`, `Stretch` in `components/Thread.tsx`). It opens into the updates and work
  folds as they were; Show all and find-in-page open it as they open any fold.
- In view stay Alex's messages, Claude's last words of each turn, its question (Needs you), its result,
  coordinator reviews, dispatcher notes and errors. A stretch of work with nothing said in it stays the old
  "N steps" line. While Claude works, the live line below shows what it is doing now.
- A turn ends where its turn number changes, not at Alex's reply: a reply sent mid-turn lands in the middle of
  the turn's steps, and the turn's last words after it are still its last words. One work fold never spans two
  turns.
- Fixed on the way: the final message showed twice when the session ended with a `STATUS:` line (the result
  step drops it). `sameText` ignores a trailing `STATUS:` line.

## 5. Decided, filed: a State doc per project

Alex wants "the major accomplishments at a glance", not raw output. Each project gets a short
**State** doc: what works now, what changed lately, what is in flight, and what waits on Alex. It
stays under about 40 lines and is written for him, not for Claude.

- **Where it lives:** in the database, one row per project, with `updated_at` and the run that last
  refreshed it, exported with the rest of `data/`. It is **not a file in the repo**. A file would
  mean a commit after every job, and conflicts between parallel shares (`docs/parallel-jobs.md`).
  CLAUDE.md stays the doc written for Claude.
- **When it refreshes:** after a job's commits land on the main copy. For parallel projects that is
  `magictodo/share.py`'s landing; otherwise it is the job's end in the dispatcher. One cheap `claude
  -p` gets the old State, the job's result, the new commit messages and the open ticket counts, and
  rewrites the State. There is one refresh per project at a time, and quota goes through
  `magictodo/quota.py`.
- **How it is shown:** the project's front page opens on it, rendered in the markdown viewer. Under it
  is a short "In flight" (running and queued jobs, Ask Alex tickets), then tickets and jobs under the
  shared list header. Raw output and logs stay behind Details.
- Tickets: **MTD-eo2dia** (generate, store, refresh; `todo state`, API, parity) and **MTD-r2d57p**
  (the front page).

## 6. Decided, filed: one markdown viewer

There is one component (built from `components/Markdown.tsx` and `ArtifactViewer.tsx`) with:

- headings, tables, code and task lists;
- links between docs;
- an outline once a doc is long;
- an Open full / Raw toggle.

It is used for State docs, Claude results and notes, Pebble descriptions and comments, `.md`
attachments and artifacts, and any project's `docs/*.md`, through a read-only route with path checks
and its `todo` command or a parity reason. Ticket: **MTD-aztc61**. Claude results then become summary
first: a reminder card on top (what was asked, the first sentence, For you / Next, the artifacts), and
the rest under one Details. Ticket: **MTD-cymbmm**, which extends `docs/design-skimmable-output.md`.

## 7. The rest, in order (epic MTD-pfzhs0)

1. **MTD-aztc61**: one markdown viewer used everywhere.
2. **MTD-eo2dia**: the State doc per project (generate, store, refresh after landing).
3. **MTD-r2d57p**: the project page leads with its State doc (waits on 1 and 2).
4. **MTD-cymbmm**: Claude results summary-first (waits on 1).
5. **MTD-i3hy0d**: the same list header on Projects, Chats and the Pebble ticket list.
6. **MTD-7ln4cv**: phone and tablet follow-ups: Browse mirrors the sidebar folds, and the tablet rail
   can hide.

Related todo tasks: **ne0r** (the chat box's attach and send buttons take too much space; Gemini's
answer is one "+" that folds them, the same move as section 4) and **wq17** (the status of the earlier
UI-rethink tickets).

## 8. Candidates for deletion (waiting on Alex's yes)

On 2026-11-19, in chat b9w0, Alex said he is open to deleting features. That reverses the "built ahead of use,
keep" rule of `docs/usage-and-streamlining-2026-11-16.md` §4.3 for whatever he approves here. **Nothing below is
deleted yet.** The list is one checklist in **Ask Alex** ticket MTD-c9wxu6. Until he answers, the hiding work in
§4 and §7 goes ahead as planned.

The evidence comes from the live databases on 2026-11-19:
- `todo metrics app` and `todo metrics http --by route` over 30 days. App events have been recorded since
  2026-11-13 and taps since 2026-11-16.
- `todo.db` events since 2026-11-13, counted by source and by the field edited.
- The voice and phrase logs in `~/.local/share/magic-todo/`.

For scale, here is what he does use. Views: chat 232, Claude 188, Today 114, Tasks/All 61, search 23. Opens of
a task: 238. From his devices: 261 adds and 80 edits, mostly `chat` (56) and `assignee` (20).

| # | Feature | Evidence (30 days unless noted) | What it costs | What replaces it | Recommendation |
|---|---|---|---|---|---|
| 1 | **Voice through HA Assist / Google Assistant** (`magictodo/voice.py`, `voicechat.py`, `voicereply.py`, `POST /api/voice`, the HA intent config, 5 tickets parked at P4) | `POST /api/voice`: 2 calls, 1 an error. `voice.jsonl` has 5 entries ever; the last real try (11-15) got "Sorry, I couldn't understand". Every `ha`-source task event since 11-13 is a `ZZ test` (4). | About 800 lines of Python, HA config that has to keep up with HA releases, and a tested path no one uses | Capture from the watch (26 events since 11-13) and the phone. The HA `/api/summary` sensor stays: HA polls it every minute and it is not part of voice. | **Cut.** It is in the original brief, so it is his call, but the watch has replaced it. |
| 2 | **`todo-nl` phrase edits** (`bin/todo-nl`, `magictodo/nl.py`, `nlguard.py`, the CLAUDE.md rule restricting it) | `nl.log` has 38 lines ever; the last is 2026-11-12, the day capture stopped going through it (todo njqt). | About 520 lines, a separate permission sandbox, and a rule every session reads | Chat with Claude, or giving the task to Claude (56 chat edits, 20 assignee edits). These do "add subtask X to task Y" with full context. | **Cut.** |
| 3 | **The dormant Keep "To-do" mirror** (the `TODO` entry and its code in `magictodo/keepsync.py`) | Retired 2026-11-16 by his decision. No `keep`-source task events since 11-09. | The code paths and a re-enable switch nobody will flip. The poller runs anyway for the housekeeper note. | Nothing. The housekeeper note and its mirror stay, and the old note stays in Keep, archived. | **Cut the code; keep the note.** |
| 4 | **Calendar's month grid and wide week** (`CalendarMonth.tsx`, `CalendarWide.tsx`, the layout switch, `/api/calendar` for those) | 4 Calendar views and 4 `GET /api/calendar` in 30 days | About 230 lines of UI, a layout switch that is always on screen, and its tests | Today's seven-day strip, and Calendar's list layout (the agenda by day) | **Cut month and wide week; keep Calendar as a list.** |
| 5 | **The Files screen** (`screens/Files.tsx`, its pin) | 0 views. Artifacts were opened 47 times, all from task pages. | About 130 lines and a place in More | The artifacts on each task page; one markdown viewer (MTD-aztc61); `todo files` stays for the CLI. | **Cut the screen** (keep the API and CLI). |
| 6 | **Ready, Blocked and Recently added as shipped pins** | Views: Ready 5, Blocked 4, Recently added 3 | Three entries in More, Browse and the `g` chords | The views stay as records; Find's "Go to" opens any of them; Tasks' Filter sheet has the same terms. | **Unpin, don't delete** (`todo view pin NAME --unpin`). |
| 7 | **The regex button `.*` in the find line** | No taps recorded since taps started (11-16) | One more control on every find line | Typing `/pattern/` still works | **Remove the button; keep the syntax.** |

### Considered and kept

These were checked too. They stay because the evidence says they are in use, or because planned work depends on
them:
- **Today's "Chat with Claude"**: 8 taps on Today in 30 days, from 2 devices. §4 moved it to Chats and Claude,
  which are one tap away in the sidebar and the phone bar. If he misses it, put it back in the Today header.
- **Android widgets**: 119 `/api/glance` polls but no ticks. The v3 phone plan (`docs/design-v3-phone-watch.md`)
  builds on them; re-check once v3 ships.
- **History**: 1 request. It is where Undo lives since toasts went (MTD-2x92vl).
- **The property editors** (due, repeat, list, tags, hide-until, estimate): 0 edits from the app. They are the
  core of his own-life use and of the brief ("clean toilets every 3 weeks").
- **The tablet and desktop layouts, the command palette and Report a bug**: he asked for three layouts, and these
  are cheap and out of the way.
- **Timing**: `/api/timing` is the slowest route (355 calls averaging 4.3 s). It feeds estimates and the
  progress bar, so the answer is speed, not deletion. MTD-y1b9vl, now closed, fixed its cache; the 30-day average includes
  calls from before that fix.
