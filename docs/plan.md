# Magic to-do: plan

Written 2026-11-09 by the planning session (ticket MTD-b4061g). CLAUDE.md has the short
version. This file has the reasoning and the facts found during planning, so later sessions
don't have to rediscover them.

## What Alex asked for

1. A to-do list on his phone. Keep was his first thought; tasks.org is fine too.
2. Completion-based recurrence: "clean toilets every 3 weeks" means 3 weeks after the day it
   was last done, however late that was.
3. Tasks that can be assigned to Claude sessions.
4. Data backed up in Google Drive.
5. Home Assistant integration, and voice through Google Assistant.
6. Free-form spoken edits ("add subtask polish the widgets to task things to polish") that
   just work. His suggested mechanism: record the phrase, let `claude -p` deal with it.

## Design

Alex's answer during planning (2026-11-09): "custom frontend is also fine. i will use it on
phone and android tablet and desktop. i just want a google keep integration for sure somehow.
i think pure local is nice, so tasks.org is more of a vibe than a thing to use."

So: our own store, our own web app, Keep as a required second surface. tasks.org is only the
model for how recurring tasks should feel (repeat after completion, hide until due, subtasks).

```
 web app (phone / tablet / desktop browser, installable) ──> server on the desktop ─┐
 `todo` CLI ────────────────────────────────────────────────────────────────────────┼─> magictodo package ─> data/ (Drive)
 Keep mirror (pinned checklist; ticks and new lines flow back) ──────────────────────┤
 HA (sensors, notifications, scripts for Google Assistant) ──> server API ───────────┘

 todo-nl "<phrase>"   claude -p that may only run `todo`   <── phrases from the Keep note or HA Assist
 todo-dispatch        claude -p per task assigned to claude (pattern copied from mailwatch)
```

- **Store.** Plain files in `data/`: `tasks.json` (current state) and `events.jsonl`
  (append-only log of every change, which is also the completion history). Written with a
  file lock and atomic replace. `data/` sits in Drive through Insync and is not committed.
  At this size (hundreds of tasks) a database buys nothing and a text file can be read,
  diffed and repaired by hand.
- **Task.** `id` (short, stable), `title`, `notes`, `parent` (subtasks to any depth, the way
  Alex's old text files nest), `list`, `tags`, `due`, `hide_until`, `repeat`
  (`every`: e.g. `3w`; `from`: `completion` by default, or `due`), `status`, `created`,
  `completed`, `assignee` (`claude`, with optional working directory, and the result).
- **Recurrence.** Completing a repeating task logs the completion, sets
  `due = completion date + interval`, reopens it and unticks its subtasks. It stays out of
  the "due" views until the new due date. The acceptance case: toilets every 3 weeks, done
  2 weeks late, is next due 3 weeks after the day it was done.
- **Server and web app.** One small Python server on the desktop, bound to the LAN and the
  tailnet, serving a JSON API and a static web app that works at phone, tablet and desktop
  widths and can be installed to the Android home screen. Away from home it is reached over
  Tailscale (`tailscale serve` gives tailnet-only HTTPS, which installable web apps need).
- **Keep.** One pinned checklist note mirrors what is due now. A poller syncs it every
  minute or two: ticked there means done here; a line added there (typed, or spoken through
  Google Assistant/Gemini: "add ... to my To-do note") becomes a task, or goes through
  `todo-nl` if it reads like a command. Keep is a surface, never the store, because
  gkeepapi is unofficial and can break; when it breaks nothing is lost.
- **Voice.** Capture gets the raw phrase onto the desktop (Keep note, or an HA Assist
  sentence trigger `todo {phrase}`). `todo-nl` turns it into `todo` commands and sends a
  phone notification saying what it did, so a mishearing is visible.
- **Claude tasks.** A task assigned to `claude` is run by `todo-dispatch` as a `claude -p`
  session; the result is written into the task's notes and the task is completed or handed
  back to Alex.

Dropped: a CalDAV server with tasks.org as the client (it was the first draft; Alex prefers
custom and local), and Google Tasks.

## Facts found during planning

- **This machine** is `desktop`, LAN `192.168.1.40`. It runs Home Assistant (2025.12.4,
  `http://192.168.1.40:8123`, config `/home/you/homeassistant`, long-lived token in
  `/home/you/homeassistant/ha_token.txt`). Docker is installed. Python is 3.10.
- **Tailscale** is on the desktop and on Alex's Pixel 8 (`google-pixel-8`). So the phone can
  reach a desktop service at home over Wi-Fi and elsewhere over the tailnet. Nothing needs to be public.
- **HA Cloud (Nabu Casa)** is active with Google Assistant connected. Alex already exposes
  HA *scripts* to Google Assistant this way (see `scripts.yaml`: "exposed to Google Assistant
  via Nabu Casa"). That path can fire a fixed script ("Hey Google, activate X") but cannot
  carry free text.
- **HA Assist** has two pipelines; the preferred one uses HA Cloud STT/TTS with the built-in
  conversation agent. HA currently has only `todo.shopping_list`. No Assist satellites.
  Phones registered: `notify.mobile_app_pixel_8` (Alex's), `mobile_app_pixel_6a`.
- **Free text into HA**: a sentence trigger with a wildcard (`todo {phrase}`) in an automation
  receives the whole phrase as `trigger.slots.phrase`. Testable without a microphone through
  `POST /api/conversation/process`.
- **Google speakers** are moving from Assistant to Gemini for Home in 2026. Google documents
  "Hey Google, add '...' to my Journal note" (appends to a Keep note). Whether "add a task"
  reaches Google Tasks from a speaker is unconfirmed. Only Alex's voice can test this.
- **Existing `claude -p` pattern to copy**: `life/home-automation/mailwatch/` (read its
  README). Poller on a systemd user timer with no AI calls; when there is work it starts a
  transient systemd unit running `claude -p ... --output-format json --permission-mode
  bypassPermissions`; one fixed unit name per job so nothing runs twice; state on disk;
  `ANTHROPIC_API_KEY` stripped so runs stay on the Max plan; token read from
  `~/.config/claude/oauth-token` (also wrapped by `~/bin/with-claude-token`);
  `CLAUDE_CODE_PRINT_BG_WAIT_CEILING_MS=0` so background subagents finish.
- **Keep access** works today: `~/.claude/skills/google-keep/keep` (see that skill). Alex
  has a Keep note titled `Housekeeper`.
- **Chore source**: `life/house/housekeeping/housekeeping.txt` (2020 housekeeper checklist:
  kitchen, laundry, bed, sweep, mop, trash, cobwebs, bathrooms, bird feeders, fish tanks).
  It lists chores but no frequencies.
- **How Alex writes tasks** (`life/personal/todo/*.txt`): tab-indented trees, notes nested
  under items, several levels deep. Subtasks and notes matter to him.

## Layout this project should end up with

```
bin/            todo, todo-nl, todo-dispatch, todo-server (thin wrappers that run the venv)
magictodo/      Python package: model, store, recurrence, cli, server, keep sync
web/            the web app (static files served by the server)
tests/          pytest, always against a temp data dir
systemd/        user units + install.sh (same shape as mailwatch/systemd)
docs/           plan.md (this), chores.md, voice.md ...
data/           tasks.json, events.jsonl, snapshots/ (in Drive via Insync; not committed)
venv/           not committed
```

Secrets stay out of Drive and the repo: `~/.config/magic-todo/` (chmod 600). Logs and poller
state: `~/.local/share/magic-todo/`.

## Order of work

1. Core package and `todo` CLI with recurrence (everything else needs it). In parallel:
   the HA free-text capture spike and the chore list draft.
2. Server and API, then the web app, then HTTPS/install and Alex trying it on his devices.
3. Keep mirror; `todo-nl`; wiring both voice routes into `todo-nl`; Alex's voice test.
4. Claude dispatcher; the `todo` skill; HA sensors and notifications; snapshots.
5. Check every sentence of the brief end to end, then plan the extras.
