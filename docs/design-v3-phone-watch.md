# Magic to-do v3: the phone, the home screen and the watch (design, 2026-11-13)

Written for Alex's todo task 8tfy:

> Use fable to think about good UI for our magic to do app and my being a power user and this not being an app for anyone but me. I will use it mostly on Android on my phone. I also want to widget especially to add on my watch and Claude should automatically take anything I add from there or at least by default yeah think in general about useful watch design for this

This is a critique of what exists plus the design to build. It follows `docs/design-v2.md`: taste
calls are made here and written down, not asked. Nothing in it is built yet. The tickets are in
section 8, in the order to build them.

The app has one user. Every choice below is for Alex: a power user, on a Pixel 8 (412x915) most
of the time, who mostly talks to it.

## 1. How Alex uses it (measured 2026-11-13, live database)

- **He captures far more than he ticks.** Since 2026-11-10 the app (source `web`) made 31 adds
  and 6 completions or snoozes.
- **Most captures are jobs for Claude.** Of his 25 real app captures, 16 (64 %) went to Claude.
- **Captures are dictated paragraphs, not titles.** Average 159 characters, longest 451. They
  come from the keyboard's voice typing ("I am inputting with voice recognition", task d8k3).
- **Voice and Keep are unused so far.** One capture each from `ha` and `keep`, both tests.
- **His own open tasks are a UI review.** Five of the eight tasks in his Inbox were about this
  app: 8tfy itself and these four, each answered below:
  - d8k3: "The add a task box sometimes drops everything except the last sentence I am
    inputting with voice recognition" (section 3.1).
  - repa: "I should be able to respond to Claude on any task … I also want a priority system …
    to tell apart little nerdy things from important things" (3.4, 3.5).
  - 0m5c: "Get rid of the little pop up … with the undo button. A more buried way to undo things
    somewhere in a menu … more things than just the most recent one" (3.6).
  - 1v0k: "a better way to … surface … when something has been completed by Claude especially
    if it is a task rather than a sub task" (3.3).

So the app is first a place to **hand work to Claude by voice and read what came back**, and
second a chore list. Today's phone layout is built the other way round.

## 2. The phone app today: what is slow, cramped or missing

Screenshots at 412x915 taken 2026-11-13: the live app (read-only) in `docs/design-v3/now-*.png`,
and every seeded scene from `web2/scripts/shots.py`. Heights are CSS pixels.

| # | Problem | Evidence |
|---|---|---|
| 1 | **Capture can lose dictated text.** | Alex's task d8k3. The box is a React-controlled `<textarea>` (`web2/src/components/CaptureBar.tsx`): the saved text is React's copy, not what is on screen, and the app re-renders on every live event while the keyboard is still composing. Enter also submits, so a dictated "new line" can send half a thought. Not reproduced here (it needs Gboard voice typing on the real phone), so the fix removes both mechanisms and the ticket reproduces it first. |
| 2 | **Who gets a capture depends on which tab is open.** | The same bar says "Add a task" on Today and Everything and "Give Claude a job" on the Claude tab. 64 % of his captures are for Claude, so the common case needs a tab switch first, and nothing on the bar says who gets it until it is focused. |
| 3 | **Today shows 6.5 rows.** | `now-today-phone.png`: title and date end at 85, the week strip at 163, the Claude strip at 249, the first row starts at 301; the capture bar starts at 792 and the tabs at 852. 491 of 915 px (54 %) are list. Rows are 65 px. |
| 4 | **Today is not Alex's list.** | 4 of the 5 Overdue rows on the live screen are the housekeeper's chores (list `housekeeper`). `views.alexs_due` keeps them out of Keep, the morning notification and `/api/summary`, but the app's Today does not use that rule. The red "7" badge is mostly hers. |
| 5 | **The Claude tab is 18 screens long.** | 14,583 px against a 788 px window. Waiting on you starts at 102 and runs 3,000 px (2 handed-back jobs, then 50 Pebble questions). Projects start at 3,145, **Finished at 4,417 (5.6 screens down)**, Jobs at 7,127, Outbox at 9,576: 150 rows, 5,000 px, mostly "Opened www.bestbuy.com/site/searchpage.jsp" (`now-claude-outbox-phone.png`). There is no way to jump between sections. This is task 1v0k. |
| 6 | **The amber "52" never goes down.** | 50 of the 52 are Pebble `Ask Alex:` tickets. The two jobs that need him today can't be told from the backlog, on the tab badge or in Today's strip ("52 need you"). |
| 7 | **Long titles are cut at about 30 characters.** | `now-everything-phone.png`: 7 of 8 Inbox rows end in "…" ("The add a a task box sometimes dro…"). Each row is 65 px tall and its second line is empty. His titles are sentences; the words that tell them apart are cut off. |
| 8 | **The capture pill and tab bar hold 123 px of every screen.** | Pill 60 px, tabs 63 px. Until it is focused the pill is only a tap target, and it is the same one tap as a button would be. |
| 9 | **Settings holds one of four tabs.** | It is used a few times a month. Search, which he asked for, is a small icon at the top right, the far corner from his thumb. The command palette is two taps away (magnifier, then the button on Search). The `help` scene in `shots.py` is broken at phone size: it times out looking for the header button that Search replaced. |
| 10 | **The task page spends 283 px on five property rows** before the subtasks (`now-task-chore-phone.png`: Due, Repeat, List, Tags, Give to Claude, 56 px each). A dictated title at 24 px takes six lines, and the notes then repeat the same text. |
| 11 | **Replying to Claude only exists on tasks that already ran** (task repa). A plain task has no way to say "Claude, do this, and here is how". |
| 12 | **No priority** (task repa). "House insurance quotes" and "widget for target temp" look the same. |
| 13 | **The toast covers two rows for 6 seconds and undoes only the last action** (task 0m5c). |
| 14 | **Touch has three gestures and nothing else.** Tap, swipe right, swipe left. Multi-select, move, give to Claude and reorder need a keyboard or mouse (design-v2 left long-press "free for the system", which in an installed app means free for nothing). |
| 15 | **Opening the app waits on the network.** The service worker is network-first with a 3 s timeout (`web2/sw.template.js`), so with Tailscale slow or reconnecting the shell can take 3 s to appear. Capture is the thing he opens the app for. |
| 16 | **Nothing outside the app.** The manifest has no `shortcuts` and no `share_target`; there is no widget and no quick-settings tile. Getting to capture is: find the icon, wait for the shell, tap the bar, tap the keyboard's mic. Four steps. |
| 17 | **Notifications can't be acted on.** `nl.notify()` sends a title and a message. "Claude needs you: …" has no Reply, and tapping it opens nothing in particular. The morning due list does have Done / Not today buttons (docs/ha.md), never yet tapped for real (MTD-3rira1). |

What is good and stays: OLED black and the five signal hues, the row design, swipe right = done,
swipe left = not today, the task page's history, the live job page, offline writes with the
outbox, Search. None of that is touched.

## 3. The phone app: the design

### 3.1 Bottom bar and capture

```
┌────────────────────────────────────────┐
│ Today      Claude     (+)    All  Search│   56 px + safe area
└────────────────────────────────────────┘
```

- **Five slots: Today, Claude, a centre +, Everything, Search.** Settings moves into the `⋯`
  menu at the top right of every screen (History, Settings, Refresh, Gestures). The always-on
  capture pill goes: the + is the same one tap, under the thumb, and gives a row back to the list.
  (2026-11-15, todo thnd: a sixth slot, Chat, between Claude and +, replaced the header chat icon so a
  new chat with Claude is under the thumb too; the + now sits one slot right of centre.)
- **+ opens the capture sheet** with the keyboard up:

```
┌────────────────────────────────────────┐
│ Look at my Lowe's order, I bought the  │
│ wrong diameter. I needed 3 inch. What  │   grows to half the screen,
│ is their return policy                 │   then scrolls
│                                        │
│ ( ! Important )  ( Today )  ( List ▾ ) │   optional, off by default
│ [   Add  ↑   ]          [  ✦ Claude  ] │   two send buttons, always both
└────────────────────────────────────────┘
```

- **No modes.** Every capture ends with one tap on *Add* (mine) or *✦ Claude*. Which tab is
  open no longer matters. A hardware Enter uses the button used last (marked with a ring).
- **On touch, Enter is a new line.** Only the buttons send. On desktop Enter still sends.
- **The text on screen is the text saved.** The textarea is uncontrolled: React never writes to
  it while it has focus, and send reads the element's own value. Every `input` event also saves
  the draft on the device (`localStorage`), so a reload, an update or a crash gives it back. The
  draft is cleared only after the server or the outbox has the capture.
- The three chips set real fields at capture time (priority, due today, list). The words are
  still saved exactly as typed (Alex's rule since 2026-11-12, task njqt); nothing rewrites them.
- Opened inside a list in Everything, the list chip is preset, as today.

### 3.2 Today

```
Today · Fri Nov 13                       ⋯
✦ 2 need you · 3 finished                ›     one 44 px line, only when not zero
IMPORTANT 2
 ○ House insurance quotes: compare the three and pick
OVERDUE 1 · oldest 2 days
 ◌ Wash coffee maker mask, tube and water chamber
   2d late · ↻ 1w · Coffee
DUE TODAY 2
 ◌ Vacuum carpets                 ↻ 2w · House
 ◌ Replace coffee maker air filter        ↻ 2w · Coffee
NEXT UP
 Sat  ◌ Wash mattress protector …
Housekeeper · 4 late                     ›     folded, at the end
```

- **One-line header** (48 px). The 30 px "Today" title and the seven-day strip go on the phone;
  Next up gets day sub-headers instead, which say the same thing in the list itself.
- **The Claude line counts only his own jobs**: handed back, and finished but unread (3.3).
  Pebble questions are not in it.
- **Housekeeper chores are out**, by the same rule as `views.alexs_due`. They sit in one folded
  line at the end. The Today badge counts only his.
- **Important** lists open tasks marked important, due or not, at most 5 and then "n more" (3.4).
- **Rows are as tall as their words.** 56 px for a one-line title with its meta beside it; a
  title may wrap to two lines here and three in Everything; the meta line is only there when
  there is meta.
- Result on the live list: about 12 rows where there were 6.5.

### 3.3 Claude: an inbox, not a scroll

A sticky row of segments under the header, each with its count. One is shown at a time; the app
remembers the last one and otherwise opens the first that isn't empty, in this order:

| Segment | Holds | Notes |
|---|---|---|
| **Needs you** | Jobs Claude handed back. | Card: title (2 lines), Claude's first 3 lines, a reply box. At most 200 px a card, so three fit. |
| **Finished** | Top-level jobs Claude completed, newest first, **unread ones first with a lime dot**. | Subtasks never get their own row. Opening one marks it read; swipe right marks it read; swipe left archives it (task bxtt); "Mark all read". This is task 1v0k. |
| **Running** | Running and queued jobs. | As now. |
| **Questions** | Pebble `Ask Alex:` tickets by project. | As now. Its count is its own. |
| **System** | Jobs (health), Projects, Orphans, Outbox. | Outbox rows are grouped per job per day ("blackfriday · 142 pages opened today"), opening to the rows. |

- **Read state is on the server** (a `seen` time per run, set by `POST /api/tasks/{id}/seen`),
  so the phone, the widget and the watch agree.
- **The tab badge is honest**: an amber number for Needs you, a lime dot when something finished
  is unread. On today's data: 52 becomes 2. Questions do not count in it.

### 3.4 Rows: long-press, selection, priority

- **Long-press a row** opens an action sheet: Done · Not today (tomorrow / weekend / next week /
  pick a day) · Important / Someday · Give to Claude / Take back · Move to… · Archive · Select.
  *Select* turns on multi-select with the bulk bar the tablet already has.
- **Priority** is a new field, `priority`: `high`, none, or `low`. In the app: **Important** and
  **Someday** ("little nerdy things"). Shown by weight, not a sixth colour: an important title is
  semibold with a small filled `!` before it; a someday title is dimmed (`fg-3`). Important sorts
  first inside every section, appears in Today's Important section, and important Claude jobs
  start first in `todo-dispatch`. Set from the capture chip, the long-press sheet, the task
  page, `todo add/edit --priority high|low|none`, and `p` on the desktop (cycles).
- **Reorder by touch** (a handle in Select mode) is the last ticket; the desktop drag code
  (`DragLayer`) already does the placement maths.

### 3.5 Task page

- **Properties are one row of chips**, not five rows: `Oct 26 · 14d late` `↻ 3w` `House`
  `#cleaning` `!` `✦`. Each opens the editor sheet it opens today. That gives back about 230 px.
- **The title is 20 px and clamps at four lines** with "more". When the notes are just the
  capture's full text, it is shown once, as the title block, not again under Notes.
- **"Tell Claude…" is pinned to the bottom of every task page** (task repa). On a job with a
  session it is today's reply box. On any other task, sending adds the message to the notes as
  Alex's instruction and gives the task to Claude. One box, everywhere.

### 3.6 History instead of toasts

- **No toast for things that worked** (done, not today, move, archive, capture, give to Claude).
  The row leaves and the phone buzzes once.
- **`⋯` > History** is the event log, newest first: "Done · Clean toilets · 2 min ago · App",
  each with **Undo**. It undoes any event, not only the last, through
  `POST /api/events/{id}/revert`, which already exists. A switch shows Claude's and Keep's
  changes too. A new `GET /api/history` lists events with a one-line description.
- **Failures still show**, as a red bar that stays until dismissed. A failed save must be seen.
- Desktop keeps `u`: it undoes the newest event of this device.
- **Changed 2026-11-13 (todo bgxn).** Alex archived something by accident and couldn't get it
  back: History's Undo on a "Given to Claude" row archived the job he had just given, a second tap
  on an undo already made said "cannot be undone (it is an undo, or already undone)", and an
  archived task's page had no way back. Now:
  - a tick, "not today" or archive made in the app brings up a small **Undo pill** in the bottom
    right corner for 8 seconds (`UndoPill` in `components/Notice.tsx`): one line, about 40 px
    tall, it covers only the end of one row and takes no taps but its own. Undo sends the inverse
    write through the outbox (undo, unsnooze, unarchive), so it works offline and simply drops a
    write that hasn't been sent yet. `u` and Ctrl+Z press it while it shows.
  - History's button says what it does: **Archive** on an "Added"/"Given to Claude" row,
    **Unarchive** on "Archived", **Not done** on "Done", **Undo** elsewhere. A row is struck
    through as soon as its undo is accepted; errors read "already undone" or "that change was
    itself an undo".
  - An archived task's page has **Unarchive** next to "Archived … ago".

### 3.7 Speed

Built 2026-11-13 (MTD-94ue2k); how it works is in docs/install.md.

- The shell is **cache-first**: the service worker serves the cached build at once and fetches
  the new one in the background; `sw-register.ts` already reloads into a new build when the app
  is next hidden.
- The app **draws the saved list first** (`mt2.snapshot`), then the fresh one, every time, not
  only when offline.

## 4. Android: capture and today's list one tap from anywhere

### What a PWA can do, and what it can't

| Entry point | From the PWA? | Notes |
|---|---|---|
| Launcher shortcuts (long-press the icon) | Yes | Manifest `shortcuts`. Needs the install to be a real WebAPK. |
| Share from another app | Yes | Manifest `share_target`. Same condition. |
| Home-screen widget | **No** | Android has no widget API for web apps. |
| Quick-settings tile | **No** | Needs a native `TileService`. |
| "Add to To-do" on selected text | **No** | Needs a native `ACTION_PROCESS_TEXT` activity. |
| Capture over the lock screen | **No** | Needs a native activity. |
| Talking to a watch app | **No** | The Wear Data Layer needs a phone app with the same package and signing key as the watch app. |
| Sending while the app is closed | Partly | Background Sync exists, but nothing can queue from a widget or the watch. |

Checked 2026-11-13: Alex's installed copy is a plain Chrome shortcut, not a WebAPK. The site is
tailnet-only, and reports differ on whether Chrome mints a WebAPK for a private host. The phone
was not on adb during this session. The first Android ticket checks it.

### The three options, and the pick

1. **PWA only**, with shortcuts and a share target. An hour of work. No widget, no tile, no watch.
2. **TWA** (Bubblewrap): a native package that shows the site in Chrome, with native extras
   beside it. It needs Digital Asset Links between the package and
   `desktop.example.ts.net:8445`. Whether Chrome can verify that against a host Google's
   servers can't reach is unclear (older Chrome asked Google's API; newer builds are reported to
   check on the device). If it fails, the app shows a browser bar.
3. **Our own Android app with the web app in a WebView**, plus native capture, widgets, tile,
   shortcuts, share targets and the watch relay in the same package.

**Pick: 3.** The widget, the tile and the watch all need native code and a native package
anyway, so the question is only where the list UI lives. A WebView shows the same `web2` build
with no rewrite, needs no asset links and no public reachability, lets the app hand the token to
the page itself (no login link), and lets a widget row open straight at `#/today/t/<id>`. The
WebView is the same Chromium engine as Chrome on the Pixel 8. Option 1 is still worth its hour
for the tablet and as a stopgap, and is its own ticket. The PWA stays for the tablet and desktop.

### The app (`android/` in this repo, package `com.magictodo`, label "To-do")

- **Modules:** `:core` (pure Kotlin: API models, the outbox rules, the glance model; JVM unit
  tests), `:mobile`, `:wear`. Versions and signing are copied from
  `devtools/wear/noisedose` (AGP 8.6.1, Kotlin 2.0.20, compileSdk 35, Glance 1.1.0, tiles 1.5.0,
  protolayout 1.3.0, play-services-wearable 18.2.0, WorkManager 2.9.1), which builds and deploys
  to this phone and this watch today.
- **Build output stays out of Drive**, like `web2`: `android/run` sets Gradle's build and
  project-cache directories under `~/.local/share/magic-todo/android-build/`.
- **Server address and token** are put in the app by `android/run install-phone` over adb, and
  kept in app-private storage. It tries the tailnet HTTPS URL, then `http://192.168.1.40:8377`
  (cleartext allowed for that one address).
- **Main screen:** the WebView, full screen, black. Back follows the hash routes. Links that
  leave the app (Drive, the web) open outside. A deep link opens any route.
- **The outbox:** every native write (capture, tick, not today, reply) is a row in a small SQLite
  table first, then sent by WorkManager with `X-Todo-Op` (the server applies an id once) and
  `X-Todo-Source: android`. Nothing typed or said is lost to a bad connection, and nothing is
  applied twice. After an hour unsent, one quiet notification says how many are waiting.

### Capture dialog (native)

A bottom sheet over whatever is on screen, keyboard up, with the same text box, chips and two
buttons as 3.1. It closes on send with one buzz. It also opens **over the lock screen** (write
only: it shows nothing from the list). Reached from:

- the widgets' **+** and **✦**,
- the **quick-settings tile** "Add to-do",
- **launcher shortcuts**: Add task, Claude job, Today, Needs you,
- **Share** from any app (text and links arrive in the box, so he can add a sentence and pick
  Add or Claude),
- **selected text** in any app: "Add to To-do".

Dictation stays the keyboard's own mic: it handles long pauses, which Android's one-shot speech
dialog does not, and his captures are paragraphs.

### Widgets (Glance)

```
Capture, 4x1                              Today, 4x3 (resizable, scrolls)
┌──────────────────────────────┐          ┌──────────────────────────────┐
│ +  Add a task…     ✦    3·✦2 │          │ Today 3 · ✦ 2          +   ✦ │
└──────────────────────────────┘          │ ✦ Ynab has a re-auth it nee… │
                                          │ ◌ Wash coffee maker mask, tube …  2d │
                                          │ ◌ Vacuum carpets             │
                                          │ ◌ Replace coffee maker air filter    │
                                          │                  updated 2m  │
                                          └──────────────────────────────┘
```

- **Capture widget:** the bar opens the dialog (Add marked), ✦ opens it with Claude marked, the
  count opens the app on Today.
- **Today widget:** jobs that need him first (amber ✦, a tap opens the job to reply), then
  overdue and due today. **Tapping the circle completes the task** then and there; the row
  greys and says Undo for 5 seconds. Tapping the title opens the task in the app.
- **Fresh enough:** refreshed after every write of its own, whenever the app comes to the
  front, and every 15 minutes (Android's floor). It shows its age when older than 30 minutes.
  A push from the server (HA's `command_broadcast_intent` to the app) is a later ticket, only if
  15 minutes turns out to annoy.
- **Push refresh: looked at 2026-11-19 (MTD-vpkygd), not built.** No complaint about stale widgets
  or watch so far (tasks and tickets searched; the widget sign-off MTD-gqabph was "fine"), so the
  ticket's condition hasn't been met. What was found, so building it later is quick:
  - *Measured:* the 15-minute WorkManager refresh mostly doesn't happen while the phone is idle.
    `/api/glance` requests from the Pixel 8 (metrics `http`) came 9 to 27 times a day, with gaps
    of up to 9 hours (2026-11-18, 10:38 to 19:48). They come every 15 minutes only while the
    phone is charging or awake (2026-11-19, 03:00 to 04:49). Doze defers the periodic work, so in
    practice "at worst 15 minutes" means "fresh when the app was last opened or the phone last
    woke".
  - *The HA command works for this:* the companion app's `MessagingManager.kt` builds
    `Intent(intent_action)` and always sets `intent.package = intent_package_name`, so it is an
    explicit broadcast and reaches a manifest receiver on Android 8+ (Android 17 included). Our
    receiver would need `android:exported="true"`. That is harmless: the broadcast carries
    nothing and only triggers a refresh. Give no `intent_class_name`, and send the notify with
    `data: {priority: high, ttl: 0}`. The HA app on the phone is 2026.10.1.
  - *The catch:* when the push arrives during Doze, our app is not on the high-priority FCM's
    temporary allowlist (the HA app is), so a receiver that fetches over the network can be
    blocked. If this is built, the receiver must enqueue an expedited one-time WorkManager job,
    not fetch inline, and the first measurement must be taken with the phone idle and unplugged.
    A force-stopped or never-opened app gets no broadcasts. Build it only if Alex says the
    widgets or watch show old data.

### Notifications (no native code: this works on the phone and the watch today)

`notify()` gains a tag, a tap target and buttons, and HA's existing
`magictodo_notification_action` automation gains the handlers:

| Notification | Buttons | Tap |
|---|---|---|
| Claude needs you: *title* | **Reply** (text input; on the watch that is voice or keyboard) → `POST /api/tasks/{id}/reply` | the job's page |
| Claude did: *title* | **Read** (marks it seen) | the job's page |
| To-do: 3 due (morning) | Done / Done / Not today (exist) | Today |

Phone notifications are mirrored to the Pixel Watch, so this alone puts "Claude is waiting on
me, answer by voice" on the wrist before any watch app exists. Not verified: that HA's Reply
action shows voice input on Wear OS (the ticket checks it on the watch).

## 5. The watch

Pixel Watch 5, Wear OS on Android 17 (API 37), round, 426 px = 213 dp across.

### What exists on the wrist today

| Route | State | Latency, result |
|---|---|---|
| Mirrored phone notifications | Work. The morning list has Done / Not today; the Claude ones have no buttons. | at once |
| Keep app on the watch (the **To-do** note) | Installed. Ticking works; a new line becomes a plain task due today. | 1 to 2 min, never Claude's |
| "Hey Google, add … to my To-do note" | Unverified by voice (MTD-4q8kyv). | 1 to 2 min, never Claude's |
| HA Assist tile ("todo …") from docs/voice.md | **Not available: the HA Wear app is not installed on the watch** (checked with `pm list packages`; the watch has Keep, NoiseDose, WearInterval, chargedebug). | n/a |

Nothing on the watch can give Claude a job, and the fastest capture takes over a minute. So
this needs our own Wear module. Installing HA's Wear app instead was considered and dropped: it
needs the "todo" prefix, has no confirm step, and can't default to Claude without guessing from
the words.

### Capture: one tap, speak, done

- **Complication** on the watch face (short text: `+` and the due count; also a plain icon
  type). One tap from the face. This is "the widget to add on my watch".
- **Tile:** the top two thirds is one button, **+ Speak**. The bottom line, "3 due · ✦ 1",
  opens the list.
- **Tap, then speak.** The system voice input opens at once (`RecognizerIntent`, free form). No
  screen before it.
- **Then the confirm screen:**

```
        ╭───────────────────╮
       │    ✦ Claude   3     │    the ring empties in 3 s, then it sends
       │                     │
       │  look into why the  │
       │  garage sensor is   │
       │  stuck              │
       │                     │
       │  [Mine]  [+]  [✕]   │
        ╰───────────────────╯
```

  - **Do nothing and it goes to Claude.** Dropping the wrist counts as doing nothing: if the
    screen turns off during the countdown, it sends.
  - **Mine** saves it as a plain task for Alex. That is the override.
  - **+** adds another spoken sentence to the same capture (the watch's recogniser stops at a
    pause).
  - **✕** discards it, with a 3-second Undo.
  - Touching the text pauses the countdown so it can be read.
  - After sending: one buzz, "✦ Sent" for a second, back to the face.
- **Settings on the watch** (two rows): default target (Claude / Mine) and countdown (3 s /
  send at once / wait for a tap). Claude and 3 s are the defaults.
- **Never lost:** the words are written to the watch's storage before anything else, then put
  on the Wear Data Layer as a data item, which waits for the phone if it is away. The phone's
  outbox sends it once (`X-Todo-Op`), with source `watch`. The screen says "Saved on the watch"
  when the phone can't be reached.
- **Target:** tap to task in the database under 5 seconds with the phone connected. Claude
  starts within seconds of that (`todo-dispatch.path`).

### What Claude does with a watch capture

It is an ordinary Claude job (routing and all), with one more paragraph in its prompt and one
more way to end:

- The prompt says: this was dictated on Alex's watch; it is short and may be misheard. Read it
  for what he meant. If you can't tell, don't guess.
- **A new last line, `STATUS: yours`,** for words that are Alex's own to-do (a chore, an
  errand, a reminder): Claude gives it a clear title, sets the due date, repeat or list the
  words ask for, takes itself off the task, and ends. The task stays open as a normal task of
  Alex's. No `needs-alex` tag and no "Claude needs you" push: nothing is waiting on him.
- What he said is always kept in `capture.text` and shown on the task page ("Said on the
  watch: …"), so a retitle can't lose his words.

This is a rewrite of a capture, which Alex removed for the app on 2026-11-12 (task njqt). It
applies only to captures he chose to send to Claude from the watch, where it is what "Claude
should automatically take anything I add from there" means in practice: a dictated "buy filters
Friday" should end up as a task due Friday, not as a job that fails or asks him a question.
Captures sent with **Mine** are never touched.

### What else is worth having on the wrist

One small app (also the tile's bottom line), one scrolling list:

1. **Needs you**: jobs Claude handed back. A tap shows Claude's question (first 300
   characters), **Reply** by voice (`/reply`), and **Open on phone**.
2. **Due**: overdue and due today, Alex's only. **The circle on a row completes it with one
   tap**; an Undo chip stays 4 seconds. A tap on the title gives Done / Tomorrow.
3. A last line: "✦ 1 running · 3 finished". Finished opens the first lines of each result.

The list comes from one small payload (`GET /api/glance`) that the phone puts on the Data Layer
whenever it changes. The watch never polls and never talks to the server itself.

### What is not worth having on the wrist

Everything and browsing by list; search; editing due dates, repeats, lists or tags; subtasks;
notes beyond the first lines; the live activity feed; Pebble questions and projects (50 of them;
they stay on the phone, and the ones that matter arrive as notifications); job health and the
Outbox; settings beyond the two above. Each of these needs reading or typing, and the phone is in
the same pocket.

### Tiles and Wear OS 7

Wear OS 7 (announced May 2026) renames tiles to Wear Widgets on a new toolkit, and says tiles
keep working for now. NoiseDose's tiles, built this week with the same libraries, run on this
watch. So the tile is built as a tile, with the proven setup, and a low-priority ticket looks at
the widget toolkit later.

**Looked at 2026-11-19 (MTD-vpkygd): stay on the tile, don't convert yet.**
- *Toolkit:* `androidx.glance.wear:wear` (Glance on Remote Compose) is still alpha: 1.0.0-alpha23,
  released 2026-11-18, with two-week alphas since January and no beta
  ([release notes](https://developer.android.com/jetpack/androidx/releases/glance-wear)). The
  old `glance-wear-tiles` is deprecated.
- *What the watch shows:* Google's
  [migration guide](https://developer.android.com/training/wearables/widgets/migration) says
  Wear OS 7 shows the widget only on watches that support partial-height cards (its example is
  Galaxy Watch). Watches without that support, with the Pixel Watch as the guide's example,
  keep showing the `TileService`. Our "+ Speak" tile is on the Pixel Watch 5 as a full-screen
  tile, the first one left of the face (added over adb 2026-11-15, todo spy7). This wasn't
  re-screenshotted for this check, because the watch wasn't on adb.
- *A 2x1 "Speak" widget:* the small card is half-height (64 dp; the large one is 2x2, 124 dp)
  and has no edge button. One big mic on a half card would be a good fit, and it would take
  less room in the carousel than a whole tile. But the Pixel can't show it yet, and on Pixel
  the library would turn a widget-only service back into a full-screen tile. Converting gains
  nothing today and costs an alpha dependency.
- *When to look again:* when glance-wear reaches beta or Pixel Watch gets partial-height
  widgets. Then add a `GlanceWearWidgetService` beside the tile, linked by the widget config's
  `group` attribute, as the migration guide says, so each watch picks the right one. Ticket
  MTD-vpkygd's follow-up is a dated `Watch:` ticket.

## 6. Server changes

| Change | For |
|---|---|
| Sources `android` and `watch` in `model.SOURCES`; History and the task page name them | 4, 5 |
| `GET /api/glance`: `{today, due: [{id, title, due, late_days, repeat, list}], needs_you: [{id, title, question, asked}], running: n, finished_unread: [{id, title, first_line, finished}], questions: n}`; Alex's only, housekeeper out; `ETag` | widgets, tile, watch list |
| `runs.seen` and `POST /api/tasks/{id}/seen` (+ `/unseen`); `/api/runs` and the `run` event carry it | 3.3 |
| `tasks.priority` (migration), `--priority`, `PATCH`, sort key, dispatch order | 3.4 |
| `GET /api/history?limit=&mine=`: events newest first with a description and whether they can be undone | 3.6 |
| `notify()` takes `tag`, `url`, `actions`; dispatch passes the task id; HA automation handles `MAGICTODO_REPLY_<id>` and `MAGICTODO_SEEN_<id>` | 4, 5 |
| Dispatch: the watch paragraph, and `STATUS: yours` | 5 |
| Web app Today uses the `alexs_due` rule (housekeeper out) | 3.2 |

## 7. How this gets built and checked

- **Order:** the phone web app first (it is used every day and the fixes are small), then
  notifications, then the Android app up to capture, then the watch capture, then the lists on
  the widget and the wrist. Section 8.
- **Web tickets** follow design-v2's standard: run the Playwright tests, look at real
  screenshots at 412x915, 800x1280 and 1440x900 of every screen touched, fix what looks off
  before closing; `ZZ test …` tasks only, archived afterwards; rebuild and commit `web2/dist/`.
  Update `web2/scripts/shots.py` when a scene changes and retake the affected shots.
- **Android and Wear tickets**, the same standard on their own ground:
  - `:core` unit tests pass (`android/run test`).
  - Headless emulator screenshots of every surface touched (`Pixel_Phone`; a round Wear AVD;
    `-no-window -no-audio`, never a window on Alex's desktop), looked at before closing.
  - On the real device when it is on adb: install by serial, exercise it with `ZZ test …`
    tasks, screenshot, re-lock. Devices are on adb only while charging, and missing is normal
    (`devtools/wear/noisedose/docs/plan.md` section 5 has the serials, the resolve one-liner and
    `tools/unlock.sh`; the `connect-watch` skill reaches the watch). If the device is not
    there: finish everything else, commit, close, and file
    `Watch: <phone|watch> on adb, install and verify <what>` (`--status blocked`) with the
    exact steps left.
  - Installing our own app over adb, by serial, and granting its own permissions needs no
    question: Alex asked for the widget and the watch app, and it needs no hands. Anything that
    needs his hands (placing a widget, a tile or a complication) is an `Ask Alex:` ticket.
  - Never play a sound on any device (NoiseDose's rule holds for anything on his wrist).
- Tests never touch the live database: native tests point at a temp server
  (`MAGICTODO_DATA=<tmp> bin/todo-server`), as the web tests do.

## 8. Tickets, in the order to build them

Priorities and blockers are set in Pebble, so `pb ready -P` gives the next one. Web tickets are
chained because each rebuilds the committed `web2/dist/`: one web ticket at a time. The Android
and watch chain (7 onward) can run beside them.

| # | Ticket | What | Answers |
|---|---|---|---|
| 1 | MTD-a8yfeq (P1, bug) | Capture never drops dictated text: uncontrolled box, drafts kept, Enter = new line on touch | d8k3, 3.1 |
| 2 | MTD-s28udt (P1) | Claude's notifications get Reply and Read buttons and open the job (phone and watch, no native code) | 4, 5 |
| 3 | MTD-vj3et1 (P1) | Phone Today is Alex's: housekeeper folded, one-line header, rows fit their words, honest badges | 3.2 |
| 4 | MTD-v1tm1e (P1) | Bottom bar with centre +, capture sheet with Add / ✦ Claude, Settings into the menu | 3.1 |
| 5 | MTD-la9368 (P1) | Claude tab as an inbox: segments, unread Finished, grouped Outbox | 1v0k, 3.3 |
| 6 | MTD-hxxf9f (P2) | PWA manifest shortcuts and share target; is the install a WebAPK? | 4 |
| 7 | MTD-haa0hw (P2) | Server: `/api/glance`, sources `android` and `watch` | 6 |
| 8 | MTD-f7a1t0 (P2) | Android app 1: project, WebView shell, on the Pixel 8 | 4 |
| 9 | MTD-gdncmd (P2) | Android app 2: capture dialog, outbox, quick-settings tile, shortcuts, share, selected text | 4 |
| 10 | MTD-70x36f (P2) | Dispatch: the watch paragraph and `STATUS: yours` | 5 |
| 11 | MTD-utex1e (P2) | Wear app 1: speak a task (complication, tile, confirm screen), Claude by default | 8tfy, 5 |
| 12 | MTD-lo4rqb (blocked) | Ask Alex: put the complication and tile on the watch and try it | his hands |
| 13 | MTD-45b7fi (P2) | Task page: chips, titles that fit, Tell Claude… on every task | repa, 3.5 |
| 14 | MTD-5jmti3 (P2) | Priority: Important and Someday | repa, 3.4 |
| 15 | MTD-2x92vl (P2) | History instead of toasts | 0m5c, 3.6 |
| 16 | MTD-rl9exb (P2) | Android app 3: widgets (Capture; Today with one-tap done) | 8tfy, 4 |
| 17 | MTD-gqabph (blocked) | Ask Alex: put the widgets and the tile on the phone | his hands |
| 18 | MTD-94ue2k (P3) | The app opens at once: cache-first shell, saved list first | 3.7 |
| 19 | MTD-m8hzk7 (P3) | Wear app 2: the list on the wrist, tile counts | 5 |
| 20 | MTD-mbmp1w (P3) | Phone rows: long-press sheet, Select, reorder by touch | 3.4 |
| 21 | MTD-vpkygd (P3) | Later: push refresh; Wear OS 7 widgets | 4, 5 |

Why this order: 1 stops the app losing what he says, on the screen he uses most. 2 is an hour or
two of server and HA work and puts "answer Claude" on the lock screen and the wrist at once. 3 to 5
fix the three screens he looks at every day. 6 is nearly free. 7 to 11 are the shortest path to
speaking a job into the watch, which is what 8tfy asks for by name; the phone capture dialog and
tile come out of the same path. 13 to 15 are his own three asks about the app. 16 and 19 add the
lists to the home screen and the wrist once capture works there. The two `Ask Alex:` tickets
are the only things that need him: placing a widget, a tile or a complication takes his hands.

## 9. Not verified, and the risks

- **d8k3 is not reproduced.** The design removes the two likely causes (React owning the text;
  Enter sending). Its ticket starts by reproducing it on the phone with Chrome remote debugging.
- **WebAPK or shortcut?** Answered 2026-11-13 (MTD-nz3gu8): a plain Chrome shortcut. No webapk package
  is installed; the icon is a pinned shortcut owned by `com.android.chrome`. The manifest shortcuts and
  share target therefore do not appear on the phone; the native app carries its own (see docs/install.md).
- **HA's Reply action on Wear OS.** Standard Android reply actions are mirrored to watches with
  voice input; HA's is one of those, but nobody has tapped it on this watch.
- **Voice input on the Pixel Watch 5 with the phone out of range** (`RecognizerIntent`). If it
  needs the phone, the capture screen falls back to the watch keyboard and says so.
- **WebView against the offline outbox.** Service workers, IndexedDB and `EventSource` all exist
  in Android's WebView; the shell ticket proves the offline tests' scenario there by hand.
- **Widget freshness** is 15 minutes at worst without the push ticket, but only while the phone
  is awake. Measured 2026-11-19: while it dozes, the gaps run to hours (section 4, "Push
  refresh").
- **A routed watch job runs with normal permissions on misheard words.** The watch paragraph
  tells it not to guess, and the trust rules in `~/.claude/CLAUDE.md` already stop anything
  binding. The Mine button and the default-target setting are the brakes.
