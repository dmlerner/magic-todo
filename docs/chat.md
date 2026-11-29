# Chat with Claude (todo task k6q2, 2026-11-15)

Alex's words: "a talk to Claude thing where I can basically feel like I'm in the normal Anthropic app but
talking to it about one of my projects, and I should be able to start that from any task or subtask as well as
from the main screen, so we'll have add-Claude and chat buttons."

Design calls were made by Claude (Alex handed v2 design to agents). Built on the Claude-job machinery that
already exists (runs, `--resume` replies, live steps, SSE, Stop), so a chat is mostly a different prompt, a
different settle and a different screen. No new tables.

## What a chat is

A **task** with an extra field `chat: {"about": <task id> | null}` (kept in the task's `extra` JSON, no
migration). Title: the first line of Alex's first message (80 characters), until haiku names it after its first
turn ("Names and projects" below); notes: the whole first message.
It is top-level (never a subtask, so a chore's checklist stays clean and the subtask hold does not apply),
assigned to `claude`, no due date, no list.

- **Folder.** From a task: the folder that task's Claude work would use (`dispatch.task_cwd` on the *about*
  task, but only an `assignee_cwd` on it or an ancestor, or a scratch folder that already exists). From the
  main screen: the project Alex picks, or none, and then the router places it from the first message like any
  new Claude task (README "Routing"). So "talk to Claude about magic-todo" lands in magic-todo and its
  CLAUDE.md loads.
- **About.** The chat prompt names the about task (title path, notes, subtasks; `todo show <id>`), so "what's
  left on this?" works.

## How it runs (dispatch)

- **First turn** = an ordinary run with `CHAT_PROMPT` instead of `PROMPT`: Alex is talking to you from his
  to-do app, as in the Claude app; answer conversationally in Markdown; you are in <folder> (its CLAUDE.md
  rules apply); you read and run things to answer, but never do the work: any request for a change
  becomes a Claude job (`todo add ... --assign claude`, Alex decided 2026-11-15) and the chat replies with
  its id; no progress-bar subtasks; no `STATUS:` line;
  keep context small. His message follows verbatim.
- **Any time** (todo szs8, 2026-11-21, Alex: "chat should support sending a second message at any time even
  before the session is fully started"). The composer is open from the moment the chat exists. A message
  sent before the first turn has a session is queued (`runner.queue_reply` with `early`, for an open chat of
  Claude's, `runs.early_reply`): on the first run if the dispatcher has made it, else in the dispatch state's
  `early` under the run's key (`POST /reply` then answers `run: null`). The new run record takes those over
  (`runner.take_early`, also a retried or resumed first turn's queued ones), and the poller starts the reply
  only once the run has a session and its own turn isn't due again. So Claude answers the first message, then
  each later one in order, as replies. Design call: answer them in turn rather than fold them into the first
  prompt (simpler, same path as a reply sent while Claude works). Early messages of a chat that is erased or
  taken from Claude before it starts are dropped (their steps stay).
- **Later turns** = the existing reply path (`POST /api/tasks/<id>/reply`, `--resume`), but the prompt is his
  text verbatim (no REPLY/FOLLOWUP framing).
- **Settle** (`finish_chat`): no status line is asked for; the run is `done` with `outcome: "chat"`; the task
  stays open and Claude's; no note is appended (the conversation is the steps); nothing is completed or
  handed back; no coordinator review, no intake sizing.
- **Priority.** Chats are like replies: Alex is waiting. They skip the pace brake, start before new jobs, and
  do not wait for (or hold) a folder another run is using (`busy_dirs`). Risk: a chat that edits files can
  meet a job working in the same project; the prompt says other sessions may be working there and to commit
  only its own changes, the same guard as Alex's own terminal sessions. They still count against
  `max_parallel`.
- **Phone.** A turn that took at least `chat_push_after_s` (60 s, `dispatch.json`) pushes one quiet "Claude
  replied: <first line>" (tag per chat, tap opens the chat). Short turns don't: he is watching.
- **Offline** (todo xs4j, Alex: "chat should still queue up a message even if I am offline"). A new chat
  and a message in a chat that has started go through the app's outbox (README "Offline"): kept on the
  device, shown at once as Alex's bubble with "Waiting to send", sent in order when the server answers
  (the op id makes a resend safe; a new chat carries the id the app gave it, which the server keeps unless
  taken). A chat made offline takes more messages at once too; they wait behind it in the
  outbox ("Any time" below). Incognito chats (nothing kept on the device) and messages with files (the upload needs the
  server) still need the server.
- **Failure.** As any run's (error step, retries for the first turn; a failed reply restores the run).
- **Ending a chat** = archive it (button on the chat screen). Stop works as on jobs.

## API

`POST /api/chats` `{text, about?, cwd?, ticket?}` → 201 `{id}`. Creates the task (source `app`) with the folder rule
above and pokes the poller. 400 on empty text, 404 on an unknown `about`. Replies, stop and activity are the
existing task routes.

## App

- **Direct address** (todo hjee, 2026-11-27). `d/chat` (or `d/c`) opens a new chat; `d/chat/<words>` opens it with
  the words in the box, not sent. In the app the same is `#/chat` and `#/chat?text=<words>`. README "Chat from the
  address bar".
- **Images** (MTD-8jdsqh). Claude runs `todo attach <chat task id> FILE` (prints `attached <ID> ...`) and writes
  `![alt](attachment:<ID>)` in its reply (the chat prompt says so). `web2/src/lib/images.ts` turns that into
  `/api/artifacts/<ID>/file` (an `<img>` linking to the full-size file in a new tab). Only that one same-origin form
  loads; remote http(s) and `data:` images stay an `[image: alt]` placeholder, so untrusted text can't plant tracking
  pixels. The file route serves only what `artifacts.check_file` allows (under `life/`, or the data dir's attachments).
- **Chat page** (MTD-5t9qlg/jj1bzd, 2026-11-16: one Claude surface). A chat is its job's page: `#/claude/t/<id>` (a full-screen page under 1200 px, a pane from 1200 px; since UI 9, MTD-lutage, drawn in the task page's frame by `TaskPage` with the same transcript as any Claude task; `screens/ChatPage.tsx` holds only the shared chat pieces; the items, with each stretch of Claude's work between two things said as one folded line and no separate Activity section, are built in `web2/src/data/transcript.ts`, tested by `web2/tests/transcript.test.ts`, MTD-0ei73e). A new chat has no title of its own: the app sends only the message and the server takes the title from its first line (`chat.create`). Old `#/chat?c=<id>` links (push notifications, bookmarks) are redirected there by `lib/router.ts`. `#/chat` (and `#/chat?about=<task id>`) is only the capture step for a new chat: it makes the chat and opens its page. Chats is a segment of the Claude tab, and (todo cbzw, 2026-11-18, Alex: "we should have top level chats button") a top-level Chats entry opens it: in the sidebar under Claude, the tablet rail and the phone bottom bar (Today, Tasks, Claude, Chats, +), `G M` and the palette. It links to `#/claude?seg=chats` and is lit there and on `#/chat`, with Claude unlit (`chatsOn` in `components/Nav.tsx`). The page looks like the
  Claude app. Alex's messages (the first message, then each `message` step) are right-aligned bubbles;
  Claude's text (top-level `text` steps, not subagents') is Markdown on the left; tool calls are
  hidden (Alex wants a dense chat). While a turn runs, a working line shows Claude's latest thought (a
  `thinking` step) or tool call instead of a fixed "Claude is working…", so Alex can tell it isn't stuck
  (todo ergx). It changes at most every 12 s (`THOUGHT_MIN_MS`, `web2/src/data/thoughts.ts`), so it never
  flashes. A tool call reads as what it is for, not its raw line (todo j37p: Bash lines all started
  `cd "/home/you/Insync/..."`): `doing()` gives the Bash call's own description as a gerund ("Simulating
  the stopping distance"), else the command minus its `cd`/`source`/`X=` hops; "Reading rei.com: <prompt>",
  "Searching the web for “q”", "Editing Chat.tsx". The raw line is the tooltip and stays on the Activity
  timeline. Tapping it opens the turn's whole chain (full thinking text, tool lines), live; the composer is pinned at the bottom (Enter sends). Header: title, folder, the about task as a
  link, Stop while running, Archive. A new chat shows the composer, the about task or a project picker
  ("Let Claude pick" by default, then the projects the app already knows), and the recent chats. Opened from a
  task, ticket or list (`?about=`, `?ticket=`, `?view=`) it shows only that chat: the about card and the
  composer, focused, no chat list (todo jes5, Alex: "we should be in the chat immediately").
- **Buttons.** "Chat" next to the give-to-Claude control on every task page (task or subtask) and in the row
  sheet; "Chat with Claude" on the main screen (Today header on tablet/desktop; on the phone the Chat tab in the bottom bar, todo thnd, and the `⋯` menu) and on the
  Claude screen (a button only: it lists no chats).
- **Where chats show** (todo d295, 2026-11-15). Alex: chats "should just be on the chats page". A chat is a
  conversation, not work Claude did, so it never sits among tasks, jobs or their finished files. The rule:
  - **Listed** only as the Chats segment of the Claude tab (reached from the top-level Chats entry too) (and the plain new-chat screen's recent chats; not one opened about a task), with the chat search. Not on Today, Everything,
    Ready, Blocked, the Claude screen (no Chats block above Needs you / Finished / Running, and no rows in them),
    the task pickers, the Keep note or the unread count. One exception, Alex's later ask (todo 4v87,
    2026-11-25): **Catch up** (`docs/triage.md`) lists a chat whose newest reply he hasn't read, sorted by
    importance with the rest of the backlog; `is:unread` matches such chats, the Claude tab's Unread says
    `is:unread -is:chat`, and opening the chat marks it read.
  - **Order** (todo sb03, Alex: "ordered by last time I talked in them"): every chat list (the Chats segment,
    recent chats, the empty search, the watch's glance, the server's chat search) puts the chat Alex last sent
    a message in first. Each message he sends stamps `chat.said` (`runs.reply`); a chat with none yet goes by
    when it was made (`chat.last_said`, web2 `chatsearch.ts` `lastSaid`).
  - **Found** by the general Search screen too, but in its own "Chats" group (`data/search.ts` `chats`), and a hit
    opens the chat (`#/claude/t/<id>`), not its task page.
  - **Entered** from "Chat with Claude" buttons (main screen, Claude screen, every task page, row sheet, palette):
    they open the Chat screen; none of them lists chats.
  - **Pushed** to the phone only when a turn ran long enough that Alex has likely looked away (`chat_push_after_s`).
  - History keeps its "added" line for a chat, like anything else Alex did.

## Chat opens in the task (docs/design-panes.md 7, 2026-11-25)

A chat about a task no longer takes Alex away from the task. The task's page gets a quiet **Chats** part
(`components/TaskChats.tsx`) once it has a chat that is not archived, hidden or incognito: the newest chat
(by when he last spoke) open in place with its transcript and a pane menu (Full screen, Pop out, Copy link,
Hide), older chats as one line each (a click makes that one the open one) and a "New chat" button. The data is
unchanged: a chat is still a top-level task with `chat.about`; the page finds its chats on the client.

- **Entry points, none of which navigates:** the composer's Chat button (with text: the message goes to the
  open chat, or starts the first one; with nothing typed: chat mode only), "Chat with Claude" in the task's
  menu and `Shift+C` on the task (or on its row's cursor, which opens the task first). All turn on **chat
  mode**: a chip "Chat about this task x" above the box, placeholder "Ask Claude about this..." (no chat yet)
  or "Message...", Send and Enter go to the chat, no Chat button. The "x" returns the box to Reply or
  "Say what Claude should do...". Chat mode is kept per task for the app session and a page opens in it within 30 minutes of Alex last chatting there; outside it a chip says Send goes to the task, not the chat (todo jxsx, `docs/design-panes.md` 7.2).
- A second message continues the same chat (one side conversation per task); "New chat" makes the next one
  start a fresh chat. Files can be attached once the chat exists (they go to the chat).
- The new chat is drawn at once from the outbox, before the server has made it, so its first activity fetch can
  answer 404. The store asks again when the chat's create is answered, and when a step of a watched task comes in
  with no activity loaded; a step that arrives while a fetch of its task is out is merged into that fetch's answer
  (`web2/src/data/store.tsx`, MTD-gewesc). Without this the second message reached the server but never showed.
  While the first message is still on its way the box ignores Enter (the words stay in it).
- The chat's own page (`#/claude/t/<id>`) is the full-screen form of the same thread; its "About: ..." link goes to the
  task's permalink (`#/i/task/<id>`), which opens the task with its chat inline.
- **Tickets and quotes, inline too** (docs/design-panes.md F10, 2026-11-25): a ticket's pane has the same Chats part
  (chats whose `chat.ticket` is that ticket) and composer chat mode ("Chat about this ticket"), turned on by the bar's
  Chat button, `Shift+C` and an Ask Alex answer box's Chat button (which with words typed starts or continues the
  chat in place); "x" brings the answer box back. Selected text in a task's page, a ticket's pane or a chat's page,
  and "Chat about this part" on a result, go into that item's inline chat as a **quote**: a chip above the box with
  its own "x", sent with the next message (a new chat's `chat.quote`, else `POST /reply`'s `quote`, `todo reply
  --quote`), and drawn above that message in the thread.
- Kept: `#/chat` and `#/chat?about=<id>` (old links, a chat about a list, and any "Chat about this" whose item is
  not on screen to take it: an archived task, read-only) and incognito chats (made on the Chats screen, never inline).

## From a reply box (todo 8fgc, 2026-11-17)

Alex's words: "anywhere i could respond to claude, i also should be able to chat more synchronously, e.g. on a
needs you ticket response."

Design calls (Claude's):

- **A chat button beside Send** on every box he answers Claude in: a job's answer bar and reply box, Tell
  Claude, the Claude tab's Waiting cards, and an Ask Alex ticket's answer box (`ReplyBox` `onChat`,
  `components/ChatAbout.tsx`). What is typed becomes the chat's first message and the chat page opens at once
  (through the outbox, so it works offline); with nothing typed it opens the new-chat screen about that ticket
  (`#/chat?ticket=<project key>:<id>`). On a task's own page the chat opens inside the task instead (above).
- **A chat about a job forks the job's session.** `chat.create` records the about task's latest session
  (`chat.fork`) and runs the chat in that run's folder; the first turn is `claude -p --resume <job session>
  --fork-session` (`Owner.fork_from`, `runner.claude_cmd`) with `FORK_PROMPT`: a side conversation in a copy of
  its session, nothing reaches the job, don't carry on its work. So the chat knows everything the job did and
  why it asked. The job's own session is untouched. Later turns resume the chat's own (forked) session as usual.
  If the transcript is gone, or the chat is incognito, it starts fresh with the job's notes and its last
  result in the prompt (`HANDED_BACK`).
- **Sending the answer back.** When Alex says so ("tell it to go with B"), the chat runs `todo reply <job>
  "<answer>"` (`SEND_REPLY`), which continues the job's own session exactly as the answer box would. For a
  ticket it runs `todo ticket answer <id> "<answer>"` (`SEND_TICKET`). Only when he asks.
- **A ticket chat** (`chat.ticket = {project, id, title}`, `chat.check_ticket`: an existing absolute folder and
  a Pebble id) runs in the ticket's project; its prompt names the ticket and says to read it with
  `todo ticket show`. CLI: `todo chat --ticket ID TEXT`.
- **A chat about a list** (UI 15b, 2026-11-18): `Shift+C` on a list with nothing chosen, or the line's "Chat
  with Claude about <view>", gives `chat.view = {name, query, ids}` (`chat.check_view`). The prompt
  (`chat.view_block`) names the view and its filter and lists what it showed, in order, with ids (up to 120
  lines). CLI: `todo chat --view NAME TEXT` (a saved view). Selecting text in a task's page or a ticket's pane
  offers "Chat about this" with the text as the `quote`; a quote works with `--about`, `--ticket` and `--view`, and
  on a message in a chat that has started (`todo reply --quote`, F10).
- Checked live 2026-11-17: a needs-alex ZZ test job asked "red or blue?"; a chat about it (forked session)
  explained its recommendation, then on "tell it to go with blue" ran `todo reply`, and the job resumed and
  finished.

## Hearing back (todo 94rw, 2026-11-18)

Alex's words (in a chat): "allow chats to be notified when a task completes, so the chat can tell me how it went."

Design calls (Claude's), built in `magictodo/chatwake.py`:

- **Who follows what.** A job a chat files is followed by that chat, automatically: the runner gives every
  chat turn `MAGICTODO_CHAT=<chat id>`, and `todo add|edit ... --assign claude`, `todo capture --claude`,
  `todo again` and `todo reply <job>` (relaying Alex's answer) run from it set `notify_chat: {chat, since}`
  on the job. Opt out with `--no-notify-chat` (the chat prompt mentions it, for "don't bother telling me");
  `--notify-chat CHAT` on add/edit follows by hand from anywhere. Incognito chats can't follow (they can't
  write the list anyway). What the job already did before it was followed is not news (`seen`).
- **When.** Each settle of a followed job's run: done, handed back with a question (needs Alex / Ask
  Alex), or failed for good. Not Stop (Alex did that himself), not retries in between.
- **How.** The poller (`chatwake.wake`) queues an automatic message on the chat's session, the way `todo
  reply` queues Alex's, before it starts queued replies: "[Automatic message ... not from Alex: a job you
  filed finished.]", each job's id, title, outcome and result (1500 characters), then "tell Alex briefly
  how it went, then carry on as the conversation calls for: file follow-up jobs, reply to a job, or wait
  if the next decision is his" (todo s0jz). The chat answers in its own words and that turn is
  pushed to the phone always (not only after `chat_push_after_s`: he isn't watching), with Reply.
- **Batching.** Every job that settled since the last poll goes in one message; a wake-up still queued (the
  chat is busy with Alex's turn) takes later jobs too and is rewritten, so several at once are one turn.
- **Rounds of work.** A woken turn is a normal chat turn: it can file new jobs and reply to them, and they
  follow the chat too, so a conversation can carry on doing work in rounds. There is no special guard
  (Alex, 2026-11-18, replacing a first "no loops" rule that refused Claude work in a woken turn): the
  usual `max_parallel`, `max_attempts` and weekly usage check limit it like any other work.
- **One chat per job.** `notify_chat` holds one chat. A reply or `again` from another chat's session
  doesn't take over a job whose chat can still be woken (`chatwake.follow`); `--notify-chat` by hand does.
- **Once per settle.** A job is told about each settle once (`told` on its run), and once it is done its
  subscription is dropped, so a repeating job does not wake the chat every cycle. A handed-back job stays
  followed: Alex answers, it finishes, the chat hears.
- **A chat that is gone** (archived, completed, erased, no longer Claude's): skipped, logged, subscription
  dropped. Archiving a chat is how Alex ends it; waking it would bring it back.
- **In the app** the message shows as a small centred note, "Job finished: qmvc (Piano app × tab)", not as
  Alex's bubble (`Thread.tsx` `note`); the Activity timeline labels it "Dispatcher". Chat search skips it.

## From the watch (todo 4xk5, 2026-11-16)

A chat started on the watch, or answered from a notification's Reply, is a "wrist" chat: every answer is pushed
whole with a Reply button. The watch app has a Chats screen fed by the glance, and a walkie-talkie (hold to talk, the answer spoken;
`POST /api/chats/<id>/voice`, `voicechat.py`; such a chat is `chat.voice` and is not routed). All the options,
real-time audio included: `docs/watch-chat.md`.

## Files (todo ge9a, 2026-11-15)

Alex's words: "I want to be able to attach files and such to a chat just like I can a task should be identical."

Design calls (Claude's):

- **Same buttons, same storage.** The chat composer has the task page's Photo (phone and tablet), Record and
  File buttons, as slim icons in a row under the text with a small Send at its right (todo rrfw: the text
  gets the box's full width), plus drag and drop onto the chat and pasting a screenshot. A chat is
  a task, so its files are ordinary attachments: `POST /api/tasks/<chat>/attachments`, kept in
  `data/attachments/<chat id>/`, served, downloadable and opened in Drive exactly as a task's
  (`web2/src/components/ChatAttach.tsx` reuses Attachments.tsx's `upload` and recorder).
- **Files go with a message**, as in the Claude app: picked files wait as chips above the box (photo
  previews, a remove button) and are uploaded when Alex presses Send, with a progress bar on each chip. A
  failed upload stays as a chip with the reason; Send tries again (files already up are not resent). Files
  with no words send "See the attached file(s)."
- **Where they show.** On Alex's message, above his bubble, as the task page's file rows (thumbnail, open in
  the app, Download, Drive). A message's files are named by id: the first message's in the chat's
  `chat.files`, a reply's in its `message` step (`data.files`) and reply record (`files`). Images Claude
  attaches (`todo attach` + `![](attachment:ID)`) stay in its answer and never show as Alex's.
- **A new chat with files is made held** (`POST /api/chats {hold: true}`, `chat.hold`): dispatch does not
  start it while the files upload (`chat.held`, checked in `dispatch.candidates`), then
  `POST /api/chats/<id>/start {files}` lets it go with their ids. A chat whose app died mid-upload starts
  anyway after 10 minutes (`chat.HOLD_MAX`).
- **Claude is told** (`chat.file_lines`): under Alex's words in the first prompt, and appended to a reply's
  text, "He attached these files to this message ... read images with the Read tool; transcribe recordings
  with the transcribe-audio skill", then the paths. Checked live 2026-11-15: a red swatch, then a blue one in
  a reply, answered "Red" and "Blue".
- **Incognito chats take no files**: they would be in Drive, and incognito leaves no trace. The buttons are
  hidden and the upload route refuses (400).
- **CLI:** `todo chat TEXT --attach FILE...` (made held, attached, started) and
  `todo reply ID TEXT --attach FILE...`.

## Names and projects (todo pne2, 2026-11-19)

Alex: "Make chats show an ai description instead of the first sentence I typed, and their project."

- **Name.** A chat starts titled with the first line of its first message (above). Once its first turn has
  ended (the run is no longer starting, running or finishing, and Claude has said something), the
  dispatcher's poll (`chatname.name_new`, before the state lock, at most 8 a poll, 4 at once) has haiku
  (`route.ask`, metrics kind `chat-name`, about $0.0003 a chat) read his first message and Claude's first
  answer (1500 characters each) and write a 3 to 8 word description; that becomes the title and
  `chat.named` records it. Each chat is named once. Why after the first turn and not at once: the
  answer says what the chat turned out to be about ("still seeing the duplicate db meter…" became "Watch
  complication slot mix-up after test builds"); until then the row shows his first line as before.
- **Left alone:** incognito chats (their words go to no other claude call), a chat whose title is no
  longer its first line (Alex renamed it, F2 or `todo edit`; a rename while haiku is thinking wins too),
  archived or completed chats, and a chat whose naming failed twice (`chat.name_tries`).
- **His words** stay the chat's first message (the notes); search still matches them.
- **By hand:** `todo chat --name ID` names one chat again (even if named); `todo chat --name all` names
  every open chat still titled with its first line (the 2026-11-19 backfill: 46 chats, $0.011).
  `name_chats: false` in dispatch.json turns the poll's naming off.
- **Project.** Each row in the Chats list (and in search results) has a second line with a folder icon and
  the chat's project: its folder's project (`chatProject` in `web2/src/data/lists.ts`, the same
  `projectOf` the task rows use), for an incognito chat the project it is about. A search hit's snippet
  sits beside it. The chat page already showed the folder in its header.
- **Finer projects (todo bj8h, 2026-11-27).** Alex: "most claude chats pick life as the project, isnt
  there a finer level? some show no project at all." Two causes, both fixed:
  - *Bug:* life/ itself has a `.pebble`, so it is a project (key `life`). `projectOf` (and its twin
    `query.project_of`) compared depth on the part after `/life/`, and life/'s own path has none, so the
    whole absolute path counted and life/ beat every deeper project, even an exact match. Now every folder
    under life/ (Insync path or `~/gdrive/life`) is compared as `life/<rel>`, life/ itself as `life`, the
    shallowest. This also fixed the task lists: Claude tasks in a project folder were all filed under
    Life (`list_of`, the sidebar counts, the pickers' tick).
  - *A folder in an area with no project of its own* (house/lawn, home-automation/plex-htpc-setup) still
    files under the Life list, but its row (chat and task) shows the area/subfolder it is in, the way
    `billing.folder_project` names it: `house/lawn`, or just the area for a generic subfolder (docs,
    notes, ...) or the area itself (`folderProjectLabel`). Lower case: it is a folder, not a list. Why not
    file it under a new list per folder: that would add a list for every one-off folder.
  - *Scratch chats* (a scratch folder `~/.local/share/magic-todo/work/<id>`, or no folder yet, which runs
    in `work/<own id>`) show the project their run was billed to (`billing.py`, metrics.db
    `billed_projects`), in italics with a tooltip, since it is a guess from what the run worked on. It
    reaches the app as `billed` (scratch id -> project) in `GET /api/pebble` (`billing.scratch_projects`);
    a category such as "shopping research" shows as itself. No project line until the first run has been
    billed (after its first turn ends).
- Later, if wanted: rename a long chat again when it drifts (say after turn 5), or name at once from the
  first message and refine after the answer.

## Topic folders (todo pq1p, 2026-11-27)

Alex: "i think the over use of scratch is bad. i want to not lose / be disorganized in my chats. should we
be figuring out project as step 1 instead of after the fact once run ends?? surely yes" and "not sure scratch
is literally ever a good answer. like it should notice i ask cooking questions and make a folder for cooking."

**Why chats were in scratch** (a survey of 122 chats): 47 were routed with the job prompt, which says
"none" for questions and errands; 10 chats about a task that ran in scratch inherited that scratch folder;
5 (jj47, r5qn, 6rqh, erps, 3spf) were made a second after a poll had routed and were started by that same
poll in scratch, without routing (a race); 2 walkie-talkie chats are never routed up front (so they start
sooner); the rest had a folder.

**Now**, step 1 for every chat is its folder (README "Routing", where the poll part is):

- *Filed by topic.* `route.CHAT_PROMPT` (haiku, about $0.001) answers **existing**, the most specific
  project, area subfolder or topic folder for the topic, or **topic**: a new folder named for the general
  topic (`personal/cooking`, `travel`), never for the one conversation. No "none". The answer is checked
  (`route.check_topic`) and asked once more if unusable.
- *A topic folder* (`magictodo/topics.py`) is made on first use: a CLAUDE.md with the topic's one-line
  description (what the router sees next time, so the next cooking chat reuses it) and the marker
  `<!-- magic-todo topic folder (todo pq1p) -->`, and an empty `.pebble/`. That is the lightest way to
  register it: `pebble.discover` finds it, the app shows it as a project (its own list and Projects row)
  and the router lists it. No Sapling repo. The 2026-11-27 backfill made 7: `house/garden`,
  `personal/shopping`, `personal/events`, `personal/video-library`, `learning/podcasts`, `health/records`,
  `devtools/wear/alarms`.
- *The header shows the pick*: the chat page's header names the folder (its project, or the path under
  life/) and opens the folder picker. A changed folder takes the conversation along before the next turn
  (`chatmove.follow`: run cwd, transcripts, `chats/<id>/`).
- *Old chats moved* (`chatmove.py`, `todo chat --refile`): transcripts to the new folder's slug in
  `~/.claude/projects`, scratch files copied to `<folder>/chats/<id>/`, runs and folder updated. Checked
  first on a ZZ test chat (6gey): moved after its first turn, its reply recalled the code word from before
  the move and ran in the new folder. `claude --resume` finds a session from any folder anyway; moving the
  file keeps a folder's sessions together. The old scratch folders are kept (transcripts name their paths;
  2wdj's 424 MB one was not copied).

**Backfill, 2026-11-27.** The dry run over all 65 scratch chats (60 open, 5 archived) gave every one a
folder: 57 existing, 8 new topics, $0.07. The real run (the router is not deterministic) moved 60 at
once (the 61st, ngvz, was mid-turn; the sweep moved it to `devtools/booksync` at 11:58 once it was idle,
after a fix: a chat that starts talking between the sweep's pick and the move is tried again next poll,
not marked given up), $0.06. Ten picks were put right by hand with `--into`:
the four watch chats to `devtools/wear` (which has the watch-setup and brightness notes, rather than a
new `personal/watch-shopping`), a piano-app chat from `personal/games` to `music/piano`, e-paper to
`personal/eink-art`, two TV chats to `home-automation/tv-cast-tests`, billing from `health/billing` to
`health/records`, foot massager to `house/massage-chair`. The rest looked right (cooking to `house/recipes`,
lawn to `house/lawn`, FIRE to `finance/planning`, contract to `personal/legal`, ZZ test chats to
magic-todo). Lesson kept in the prompt: reuse a specific existing folder before a broad new one.

**Memory up the tree.** Claude Code keys auto memory by the exact folder, not the tree.
- A *lightweight* folder (a topic folder, or one with no `.pebble`/repo of its own) shares the memory of
  the nearest folder above it that is a real project or keeps memory of its own, else life/'s (a symlink,
  `topics.link_memory`; a memory folder with files is never replaced). So a chat moved out of scratch
  (whose memory was already life/'s) keeps what it knew, and facts don't fork.
- *Real nested projects* keep their own memory. Every run's prompt (chats and jobs) names the MEMORY.md
  indexes above its folder (`topics.memory_lines`, "Memory up the tree") to read when relevant, never
  copy, and says to save a new memory at the most general level where it is true.
- No area CLAUDE.md files were added: no area has shared context worth loading in every session yet.
- Cross-level duplicates (a fact in a project's memory and in life/'s): memory-hygiene's job (its ticket).

**Jobs** stay as they were (decision none = scratch for one-off errands): see README "Routing" for why.

## Search (todo 3g78, 2026-11-15)

Alex's words: "Add search box for recent chats well all chats I suppose we wanted to have a fast fuzzy text
search as well as a slower AI search if the user selects that button."

- **Where.** The new-chat screen's "Recent chats" has a "Search chats" box above it. Empty: the ten newest open
  chats, as before. Typed: every chat, open and archived (archived ones carry an Archived pill).
- **Fast** (as he types). The app matches at once over what it already holds (`web2/src/data/chatsearch.ts`):
  the title fuzzily (lib/fuzzy.ts, "dryr pwr" finds "Dryer power draw") or every word in the title and his first
  message as typed. 200 ms after the last key, `GET /api/chats/search?q=` (`magictodo/chatsearch.py search`)
  adds chats whose words are only further into the conversation (his later messages, Claude's answers; not
  subagents' or tool output), each with a "You: …" / "Claude: …" snippet. Title matches rank first, then newest.
- **AI** ("Ask Claude" button, `?ai=1`, `chatsearch.ask`). One `claude -p` on haiku (route.ask: no tools, one
  turn, metrics kind `chat-search`) reads a digest of the newest 150 chats (id, date, title, then each message
  cut to 300 characters, about 900 per chat) and names up to 8, best first, each with a few words on why. About
  4 s. Incognito chats are never put in that prompt. "Word matches" goes back to the fast results.
- **Claude mode** (todo 3wrp, 2026-11-19; Alex: "chat should have a fast-claude search in addition to literal,
  regex, fuzzy find"). The sparkles button on the find line, after `.*`, turns it on (`#/chat?by=claude`, so Back
  and reload keep it). Then whatever he types is a description, and a fast Claude picks the chats about 300 ms
  after the line settles: `GET /api/chats/search?q=&ai=quick` (`chatsearch.quick`). Each search is one haiku call at
  effort low (metrics kind `chat-search-quick`, about $0.0002) that reads one line per chat (the newest 400, not
  incognito): id, title, his first message's first 120 characters and 120 of his later ones, and answers ids only.
  About 1 s: the call goes to a `claude -p` already started and waiting on stdin (`magictodo/warmclaude.py`, which
  starts the next spare as each one is used and stops one left unused 20 minutes; the app asks for one with an
  empty `q` when the mode is turned on). Cold, the CLI's own start-up alone is about 1.2 s; the deep search's full
  digest about 4 s. While Claude thinks, the rows keep its last answer (or the word matches); answers are cached
  per text in the page. A `/regex/` query still runs as a regex. "Ask Claude" becomes "Look deeper": the AI search
  above, which reads the conversations and says why.
- **CLI.** `todo chat --search WORDS [--ai | --quick]` (parity).

## Incognito (todo smwj, 2026-11-15)

Alex's words: "incognito chat - it can read/write files, but has to undo any changes it makes/remove its
temporary scripts/not leave a transcript of itself. easiest model might be to only allow changing files in
its own dir ... it doesn't have to be ironclad, prompts + whatever little things are easy is fine ... it's not
allowed to send emails/mutate outside world."

Design calls (Claude's):

- **Its own folder, so nothing needs undoing.** An incognito chat runs in a fresh
  `~/.local/share/magic-todo/incognito/<id>` and may change files only there; ending the chat deletes the
  folder, so its scratch scripts go with it. A project picked (or the about task's folder) is only named in
  the prompt as context to read.
- **Enforced by Claude Code's own sandbox, not a new one** (`chat.run_cfg`): `--permission-mode dontAsk`
  (anything not allowed is refused, never asked) plus `--settings` turning on the sandbox (bubblewrap:
  Bash sees every path but the folder as read-only, and has no network) with `autoAllowBashIfSandboxed`,
  `allowUnsandboxedCommands: false`, and allow rules for the read tools, WebSearch/WebFetch, subagents and
  `Edit(<folder>/**)` (an Edit rule covers every file-editing tool). `--strict-mcp-config` drops every MCP
  server (Gmail and friends) and Skill is disallowed. Checked live 2026-11-15: a write outside was refused,
  a Bash write outside hit "read-only file system", curl was blocked, reading /etc worked.
- **The prompt** (`chat.INCOGNITO_PROMPT`) says the same in words: change nothing outside the folder; no
  email, messages, posts, commits, to-do/Keep/HA changes, memories or notes about the chat; offer a diff
  instead of an edit elsewhere. The `todo` CLI can't open the database inside the sandbox, so it reads the
  list from `data/tasks.json`.
- **No transcript.** While it runs it is a normal chat in the live database (the app needs it), but
  `store.dump` and `store.backup` leave incognito chats out, so they never reach `data/` in Drive, its `.db`
  copy or a snapshot. Its title never goes to the journal (`chat.shown_title`), its turns never push to the
  phone, and the app never keeps it in its offline copy (`web2/src/data/incognito.ts`).
- **Ending it erases it** (`chat.purge`): "End & erase" on the chat screen (`DELETE /api/chats/<id>`), or
  on its own after its idle time without activity (`chat.sweep`, each poll; see "todo qfg2" below). A
  running turn is stopped; the task, its events, steps and runs are deleted with `secure_delete` and the WAL
  checkpointed; the folder, Claude's `projects/<slug>/` transcript and per-session files (file-history,
  session-env, debug, todos), the run logs (`dispatch/logs/<id>_*`) go; its `metrics.db` rows keep only the
  numbers (cost, tokens). This is the one place a task is deleted rather than archived: Alex asked for it.
- **todo qfg2, 2026-11-15: when it is erased.** Alex: "Default: delete when you close or leave the chat" and
  "Setting: keep for a set time ... with the idle timer resetting each time you send a message".
  - Default, "When I leave": the app erases the chat (`DELETE /api/chats/<id>`, no confirm) when he navigates away
    from its screen, and on `pagehide` (page or app closed) with `fetch(..., {keepalive: true})`. Merely
    backgrounding the app (visibilitychange hidden) is not leaving. Only a real navigation away from that chat id
    erases it: `enterChat` in `web2/src/data/incognito.ts` waits a tick and checks no screen for the id came back,
    so StrictMode's dev double mount and re-renders do nothing. A running turn is stopped by `purge` as before.
  - Backup: leaving is not reliably seen on a phone, so an erase-on-leave chat is also erased after
    `incognito_idle_min` (30, `dispatch.json`; replaces the 24 h `incognito_ttl_h`) with no activity.
  - Setting "keep for a set time": 30 min, 1 hour or 1 day idle, stored per chat as `chat.keep_min` (absent =
    erase on leave). `chat.sweep` uses it instead of the 30 min backup, counted from `last_activity`, which every
    message resets; leaving then does not erase. Picked on the new-chat screen beside the Incognito switch (the last
    choice is a device pref, `useKeepPref`), changed from the chat's header select (`PATCH /api/chats/<id>`,
    `chat.set_keep`, `todo chat --set-keep ID MINUTES|leave`; at creation `--keep`). The header says what will
    happen ("Erased when you leave" / "Erased after 1 h idle").
- **Not ironclad**, as agreed: reads are unrestricted (that is the point), WebFetch can still reach a URL,
  and the nightly borg of home can catch a chat that is open at backup time.
