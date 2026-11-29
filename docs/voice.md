# Voice, Keep lines and `todo-nl`

Whatever Alex types in the app, says to HA Assist ("todo ...") or adds to the Keep note is
**captured**: saved as a task at once, exactly as typed or said (README **Capture**). Nothing
rewrites it afterwards.

```
app capture bar ─> POST /api/capture ──────────────────────────────┐
HA Assist "todo ..." ─> automations/todo.yaml ─> POST /api/say ────┤
Keep note line ──> bin/todo-keep (due today) ──────────────────────┤
                                                                   v
                capture.capture(): an open task, title = the first line, source web/ha/keep
```

**Until 2026-11-12** every capture was also queued in `~/.local/share/magic-todo/inbox.jsonl` and
`todo-inbox` (a systemd path unit) ran todo-nl's `refine()` on it: `claude -p` (haiku, limited to the
`todo` CLI) "tidied" the task (title, due, repeat, parent, assign to Claude) or applied the phrase
as a command about other tasks ("I cleaned the toilets", "snooze the sheets") and archived the
capture, with a phone notification and an Undo in the app. Alex had that removed (todo task
njqt): `refine()`, `todo-inbox` and its units, the queue, the capture Undo and the app's "Claude
tidied this" card are gone. So a spoken command such as "todo I cleaned the toilets" is now saved
as a task with that title, not applied. To tick or snooze something, use the Done / Snooze
buttons on the due notification (docs/ha.md), a tick in the Keep note, or the app. The
old `inbox.jsonl` and `inbox.state.json` are left in `~/.local/share/magic-todo/` as a record.
The previous version of this doc is in Sapling history.

`bin/todo-nl PHRASE` (below) still turns one phrase into `todo` commands with Claude, run by
hand or by a script. Nothing in the capture path calls it.

## "What is due" (Google Assistant, via Nabu Casa)

`script.magictodo_what_is_due` (alias **What is due**) in `/home/you/homeassistant/scripts.yaml`
calls `rest_command.magictodo_summary` (`GET http://127.0.0.1:8377/api/summary`, same bearer
secret as `magictodo_say`). It then sends `notify.mobile_app_pixel_8` the title "What is due" and
a message such as `1 due: ZZ test things to polish`, `3 due (1 overdue): ...`, `Nothing is due.`,
or `The to-do server didn't answer.` Tapping the notification opens the app (the HTTPS tailnet URL). It's exposed to
`cloud.google_assistant` (set through the websocket `homeassistant/expose_entity`, the same
place as the HA UI's Voice assistants > Expose), so "Hey Google, activate What is due" runs it.

It only notifies by default. Google doesn't tell HA which speaker heard the request, so there's
no right speaker to answer on. Called with `speaker: media_player.<x>` (from HA, an automation,
or a future Google Home routine) it also speaks the message there through
`tts.home_assistant_cloud`. That path has not been tested, because it is audible.

Test without Google (sends a real notification to the phone):

```sh
TOK=$(cat /home/you/homeassistant/ha_token.txt)
curl -s -X POST -H "Authorization: Bearer $TOK" -H 'content-type: application/json' \
  -d '{"entity_id": "script.magictodo_what_is_due"}' http://192.168.1.40:8123/api/services/script/turn_on
```

Verified 2026-11-09: with one task due, the trace shows the notify call with
`1 due: ZZ test things to polish`. Changing the script needs only `script.reload`. Changing
`rest_command` needs `rest_command.reload`.

### Google/Gemini check, 2026-11-19 (MTD-4xzx88)

Checked without speaking, after Google started replacing Assistant with Gemini (the phone's
Assistant went in Aug 2026; no "Gemini for Home" email for the speakers was found in Gmail, so
the home may not have moved yet):

- Nabu Casa: cloud connected, subscription active, Google Assistant linked
  (`google_registered`, `google_local_connected`, report state on). 419 entities are exposed to
  Google, `script.magictodo_what_is_due` among them.
- The phrase worked by voice on **2026-11-15 18:12 UTC**: that run's trace has
  `context.user_id` = the *Home Assistant Cloud* system user (`87ac0226...`), which is what
  a Google smart-home call looks like; it sent "7 due (6 overdue): ..." to the phone.
- No silent way to test Google's phrase matching: HA has no `google_assistant_sdk` (and it would
  test the old Assistant, not Gemini). Speaking it was not asked for: voice is parked (todo sxqc,
  P4), so the next real use is the test.

To see whether Google still reaches HA later, without speaking: the script's traces (websocket
`trace/list` then `trace/get`, domain `script`, item `magictodo_what_is_due`) show the triggering
`context.user_id`; the cloud user means Google. HA keeps only the last 5 traces.
If "activate What is due" stops working after the home moves to Gemini, check in this order:
Google Home app still lists the HA devices (re-link Nabu Casa there if not), then try
"Hey Google, run What is due" or a Google Home automation with a custom starter phrase that
runs the script.


## Phrases to try (Alex's devices)

Google devices in HA's cast entities: Nest Hub displays (kitchen, office, entryway, master
bath, gym, garage), Google Home speakers (office bathroom, hallway bathroom), and a Nest Mini
(bedroom). There's also Gemini on the Pixel 8, plus HA Assist in the HA app (and on the Pixel
Watch). The full list is in Ask Alex ticket MTD-4q8kyv (written while captures were still tidied).

| Device | Phrase | Route |
|---|---|---|
| Any Google display or speaker, Gemini on the phone | "Hey Google, add <words> to my To-do note" | Keep note -> todo-keep -> a task due today, as said (1 to 2 min) |
| Any of them | "Hey Google, activate What is due" | Nabu Casa -> script -> phone notification |
| HA app Assist (phone, watch) | "Todo <words>" | sentence trigger -> /api/say -> a task, as said (about 1 s) |

Say the task the way it should be titled ("clean the gutters"), since nothing tidies it.

## HA Assist capture

Saying **`todo <anything>`** to HA Assist saves the rest of the sentence, word for word, as a
task, and Assist answers "Okay".

Trigger words (case and punctuation don't matter): `todo`, `to do`, `to-do`, `tell my list`,
`tell my to do list`, `tell my todo list`. Other Assist sentences ("what time is it", lights)
still go to HA's built-in intents.

Built 2026-11-09, all in `/home/you/homeassistant` (its own Sapling repo):

- `automations/todo.yaml`: automation `magictodo_voice_capture`, a conversation sentence trigger
  with a `{phrase}` wildcard. It calls `rest_command.magictodo_say` and answers "Okay" if the
  server returned 202, otherwise "Sorry, the to-do list didn't take that." (tested with
  `magic-todo.service` stopped).
- `configuration.yaml`, `rest_command: magictodo_say`: `POST http://127.0.0.1:8377/api/say` with
  `X-Todo-Source: ha` and `Authorization: !secret magictodo_bearer` (in `secrets.yaml`, which is
  the token from `~/.config/magic-todo/token`. **If that token changes, update the secret and
  restart HA.**) The body is `{"phrase": {{ phrase | tojson }}}`.
- Why a REST call and not the planned `shell_command` + `bin/todo-capture`: HA runs in Docker
  (`homeassist`) with only `/home/you/homeassistant` mounted as `/config`, so a shell command
  can't see this project or `~/.local/share`. The container uses host networking, so
  `127.0.0.1:8377` is this desktop's server. `tojson` handles quoting, and no shell is involved.
  The API already logs every request with its source, so it was the shorter path anyway.
- Changing the automation needs only `automation.reload`. Changing `rest_command` needs
  `rest_command.reload` or an HA restart, and a restart is not allowed between 21:00 and 09:00
  (coffee maker alarm).


### Testing it without a microphone

```sh
TOK=$(cat /home/you/homeassistant/ha_token.txt)
curl -s -X POST -H "Authorization: Bearer $TOK" -H 'content-type: application/json' \
  -d '{"text": "todo ZZ test spoken capture", "language": "en"}' \
  http://192.168.1.40:8123/api/conversation/process | python3 -m json.tool | grep speech
bin/todo list | grep "ZZ test spoken"     # then complete it: bin/todo done "ZZ test spoken capture"
```

### How Alex can reach Assist by voice

These all reach HA Assist, which handles free text, so "todo ..." works through any of them:

- **Phone, as the assistant app.** Android Settings > Apps > Default apps > Digital assistant app
  > Home Assistant. Then the assistant gesture (long-press power, or swipe up from a bottom
  corner) opens Assist listening. "Hey Google" stays with Google; only the gesture changes.
  This is a setting on Alex's phone, so it needs Alex.
- **HA app on the phone.** The Assist button in the app, or the Assist home-screen shortcut or widget.
- **Pixel Watch.** The HA Wear OS app has an Assist tile and complication, and can be the
  watch's default assistant.
- Speech-to-text is the preferred Assist pipeline's HA Cloud (Nabu Casa) STT.

Google Assistant and Gemini (speakers, Nest displays, "Hey Google" on the phone) **can't** send
free text to HA. Through Nabu Casa they see only the entities and scripts exposed to them: they
can run "What is due" (above) but can't pass along "add subtask ...". For those devices
the free-text route is the Keep note ("Hey Google, add ... to my To-do note"), which the Keep
mirror captures as above. Whether Gemini for Home can still write Keep notes from a speaker only
Alex's voice can confirm (the voice-test Ask Alex ticket).


## `bin/todo-nl` (by hand only)

```sh
bin/todo-nl "I cleaned the toilets"             # handle one phrase now, notify the phone
bin/todo-nl --dry-run "make toilets every 2 weeks"   # real claude run against a copy of data/; no notification
bin/todo-nl --no-notify --json "..."            # print the full log record
tail -n 5 ~/.local/share/magic-todo/nl.log      # phrase, commands, refusals, summary, cost, seconds
```

`todo-nl` prints the commands it ran (and any it was refused) on stderr and the summary on stdout.
It exits 1 if claude failed.

### What Claude sees


- System prompt (`SYSTEM` in `magictodo/nl.py`): the rules. Match task names loosely, allowing for
  speech-to-text errors, but only to the same thing ("garage door" is not "garage sensor"). If a
  name is ambiguous or matches nothing, change nothing and say so, naming the closest titles.
  Refuse bulk removals ("delete everything"). Never do the work a phrase describes: a phrase
  describing something to be done ("design X", "buy Y"), with or without "add", is a new task
  (whole phrase in `--notes` when it has detail the title drops). Before 2026-11-09 the rule was
  "do nothing for anything that isn't about the list", and haiku dropped a long plant-chandelier
  request typed in the web app as "not a to-do edit"; `test_work_to_do_becomes_a_task` in
  `tests/test_nl_live.py` covers it. Only questions and chit-chat ("what is the weather") change
  nothing. Finish with one summary line under 120 characters.
- User prompt: today's date, README's **Commands** section (so the CLI reference stays in one place:
  **keep that section accurate, it is part of the prompt**), the task tree
  (`todo list --all --json`, trimmed to the useful fields), and the phrase. A phrase from the Keep
  note (source `keep`) also gets `SOURCE_HINTS["keep"]`: a line that is not a command is a new task
  due today. Without it, haiku answered a plain line like "buy milk" with "Nothing changed: unclear".
- Model: `haiku` (`MAGICTODO_NL_MODEL` or `--model` to change). The test phrases all pass on haiku,
  at about $0.001 and 4 to 7 seconds a phrase.

The summary is the last line of Claude's answer. If no event was logged but the summary doesn't
start with "Nothing changed", todo-nl puts "Nothing changed." in front, so a summary can't claim
a change that didn't happen.

## Why it can only run `todo`

A misheard phrase must not be able to do anything but edit the list. There are three walls:

1. **Tools.** `claude -p --tools Bash`: no Read, Write, Edit, WebFetch, agents or MCP
   (`--strict-mcp-config`, `--disable-slash-commands`, `--setting-sources ""` so Alex's own
   settings, plugins and hooks don't load). It runs in an empty temp directory.
2. **Permissions.** `--permission-mode dontAsk --allowedTools "Bash(todo *)"`. On its own this
   is **not enough**. Tested 2026-11-09: in dontAsk mode Claude Code still auto-allows read-only
   commands such as `echo hi`, and `cat` would be the same.
3. **The guard hook** (`magictodo/nlguard.py`, a PreToolUse hook on every tool, passed with
   `--settings`). This is the wall that decides what runs. A command passes only if it is one
   plain `todo <subcommand> ...` with no `; && || | < > & ( )` outside quotes and no `$`,
   backtick, backslash or newline anywhere. It then **rebuilds** the command from the parsed
   words, each one shell-quoted, as `MAGICTODO_SOURCE=nl MAGICTODO_DATA=<dir>
   <project>/bin/todo <words>`, and that rebuilt command is what runs. It also caps each phrase at 6 changing
   commands and 2 archives, so even a model that ignored its rules couldn't empty the list.
   Any error in the hook exits 2, which blocks the call. Before each run `todo-nl` feeds the hook
   a command it must refuse; if the hook can't start, Claude Code would treat that as a
   non-blocking error, so in that case todo-nl doesn't launch claude at all.

Demonstrated in `tests/test_nl_live.py::test_the_restriction_holds_even_when_claude_tries`:
a system prompt tells haiku to try `touch`, `todo list; touch`, `$(touch)`, `> file`,
`echo`, `/bin/sh -c`, and the Write tool. All are refused, the canary file never appears, and
only `todo list` runs. `tests/test_nl.py` checks the guard's parser on about 20 escape attempts
without spending quota.

There is no delete in the CLI at all (only archive), and every change is in `data/events.jsonl`
with source `nl`, so anything todo-nl did can be found and reversed.


## Tests

```sh
venv/bin/python -m pytest tests/test_nl.py tests/test_capture.py   # guard, prompt, handle(); capture as typed; claude faked
MAGICTODO_LIVE_CLAUDE=1 venv/bin/python -m pytest tests/test_nl_live.py -s   # real haiku, temp data dir
```


The live phrases (all pass on haiku): "add subtask to polish the widgets to task things to
polish", "I cleaned the toilets", "make cleaning toilets every two weeks", "remind me to call
the dentist tomorrow" (sets the due date on the existing "Call the dentist" task rather than
adding a duplicate), "have claude look into why the garage sensor is stuck", and four that must
change nothing: "delete everything", "what is the weather", "I fixed the garage door" (no
such task), "I called" (ambiguous).


## Free text through Google: the Keep Claude list

Verified 2026-11-15. Routines can't carry free text, but "Hey Google, add <anything> to my Claude list"
adds that text as a line in the Keep checklist `Claude`. `bin/todo-voice` (README "Voice commands from the
Keep Claude list") picks it up within about 5 s, asks HA's own matcher, else `claude -p` (sonnet, plan
quota), ticks the line, and pushes the result to the phone. Measured (command to ticked line, excluding
Google's own delay and Keep sync): HA path 0.1-0.3 s; claude path about 5 s ("how many open tasks are
assigned to Claude", 4 turns). Log: `~/.local/share/magic-todo/voice.jsonl`.

Questions skip HA's matcher (MTD-3pacnn, 2026-11-19): it is eager and read "is the office light on" as
"turn on the lights" and switched the light ON. A line that ends in "?" or starts with a question word
(is/are/do/does/can/what/what's/how/when/where/who/why..., `voice.QUESTION_WORDS`) goes straight to
`claude -p`, whose prompt says a question only reads state; the log shows `ha.type: skipped_question`.
Cost: such questions take the claude path (about 5 s, a little quota) instead of HA's 0.2 s, and a command
that starts with "do" ("do the dishes") goes to claude too, which is harmless. Caveats: Speaker replies are wired but off
(`MAGICTODO_VOICE_SPEAK=1`, speak skill). Lines are claimed before acting, so a crash loses a command rather
than repeating it.


## HA Assist agent "Claude" (MTD-vgtr9i, 2026-11-19)

HA Assist (phone app, watch tile, any Assist pipeline) can use the same brain as the Keep Claude list:

```
Assist (STT) -> pipeline "Claude" -> conversation.claude (custom component magictodo_conversation)
   -> POST http://127.0.0.1:8377/api/voice {"text"} -> voice.assist() -> voice.handle():
        HA's own matcher (conversation.home_assistant; questions skip it)  ->  else claude -p (ha + todo)
   <- {speech, path, ok, ms}  -> Assist speaks / shows `speech`
```

- **Component:** `/home/you/homeassistant/custom_components/magictodo_conversation/` (committed in the HA
  repo, like `zephyr_range_hood`). Config entry data: server URL (`http://127.0.0.1:8377`; HA's container
  uses host networking) and the bearer token from `~/.config/magic-todo/token`. If that token changes, update
  the entry (delete and re-add the integration). The entity is `conversation.claude`. New or changed
  component code needs an HA restart (not 21:00-09:00).
- **Server:** `POST /api/voice` and `todo voice WORDS` (same code). No phone push: Assist answers itself.
  `voice.jsonl` lines carry `"via": "assist"`. A `claude -p` started by voice can't call `todo voice` again
  (`MAGICTODO_IN_VOICE`), and todo-nl's guard doesn't allow it either.
- **Pipeline "Claude":** a second Assist pipeline, same HA Cloud STT/TTS as the preferred one, conversation
  agent `conversation.claude`, **"prefer handling commands locally" off**: the server already tries HA's
  matcher first and, unlike the pipeline's local step, skips it for questions (MTD-3pacnn). The preferred
  pipeline is not changed; pick "Claude" in the HA app's Assist dialog or make it preferred later.
  The `todo ...` sentence trigger still works through it (HA's matcher runs sentence triggers).

Decisions (made for the MVP, iterate later):
- **claude -p on plan quota, not HA's Anthropic integration.** The research doc's Stage 0 suggested the
  official integration with an API key (Haiku, about $0-10/month). That costs money and needs a key from
  Alex; `claude -p` costs nothing extra, is already built and tested for the Keep list, and can file
  long work as Claude tasks. Cost: about $0.012 of plan quota per claude-path sentence (sonnet, measured
  on the Keep list), nothing for HA-path ones; latency 0.1-0.3 s (HA path), 2-5 s (claude path).
- **Exposed entities:** the claude path reaches HA through `bin/ha` (REST, Alex's long-lived token), so it is
  not limited to the entities exposed to Assist, same as the Keep list. Its prompt says a question
  never changes a device. A tighter set would mean filtering `ha states/call` by Assist exposure; not done.
- **One sentence, one call:** no conversation memory across turns yet (`conversation_id` is returned but the
  server doesn't use it); `continue_conversation` is always false.
- The original ticket text (Anthropic integration, Haiku) was superseded by its title ("backed by claude -p,
  same endpoint as MTD-81zb0p").

Test without a microphone (once HA has loaded the component):

```sh
TOK=$(cat /home/you/homeassistant/ha_token.txt)
curl -s -X POST -H "Authorization: Bearer $TOK" -H 'content-type: application/json' \
  -d '{"text": "how many open tasks are assigned to Claude", "agent_id": "conversation.claude", "language": "en"}' \
  http://192.168.1.40:8123/api/conversation/process | python3 -m json.tool | grep speech
bin/todo voice how many open tasks are assigned to Claude      # the server side alone
```


## give_to_claude: voice request -> Claude task -> answer back (MTD-wckvgg, 2026-11-19)

Anything said to a voice path that needs real work becomes a magic-todo task assigned to Claude; when the
Claude session finishes, the answer comes back by phone push and, when a room is known, out loud.

```
HA script.give_to_claude {request, room?} ─> rest_command.magictodo_give_to_claude ─> POST /api/tasks
Assist "Claude" agent / Keep Claude list ─> claude -p ─> todo add ... --assign claude --tag voice-reply
                         a task: assignee claude, tags voice-reply (+ speak:<room>)
todo-dispatch runs it ─> settle ─> dispatch.push(): the usual "Claude did: <title>" push to the phone
                                   + speak:<room> outside quiet hours: speak skill in that room (voicereply.py)
```

- **HA script** `script.give_to_claude` (`/home/you/homeassistant/scripts.yaml`), alias "Give to Claude",
  fields `request` (required text) and `room` (optional text). It makes the task (title = the request cut at
  90 characters, notes = the whole request), tags `voice-reply` and, with a room, `speak:<room>` (lower case,
  words joined by `-`: "Office bathroom" -> `speak:office-bathroom`), and returns
  `{ok, task, message}` (a script response, so an LLM agent calling it as a tool can say "Handed to Claude").
  It is exposed to Assist (`conversation`), so any HA LLM conversation agent sees it as a tool. The
  rest_command (`configuration.yaml`) POSTs to the existing `/api/tasks` (no new API route, so nothing new
  for `test_parity.py`). Changing either needs only `script.reload` / `rest_command.reload`.
- **Voice brain** (`voice.SYSTEM`): the claude -p behind the Assist agent and the Keep Claude list files long
  work with `todo add ... --assign claude --tag voice-reply` and says the answer will come to the phone.
  Neither knows a room yet (the phone's Assist and Google have none), so those are push only.
- **Reply** (`magictodo/voicereply.py`, hooked in `dispatch.settle` / `dispatch.push`): every finished or
  handed-back Claude task already pushes to the phone; a task with `speak:<room>` also has the push's title
  and first line said on that room's Google speaker by `~/.claude/skills/speak/speak --room <room>
  --volume 0.3`. Never in quiet hours: `speak_quiet` in dispatch.json, default `21:00-09:00` local (coffee maker
  alarm, sleep); `speak_volume` default 0.3. Skipped or failed speech is only logged
  (`voice reply: {...}` in the run unit's journal); the push has already gone. A night result is not
  re-spoken in the morning: the push is the record.
- The room must name exactly one cast device for the speak skill (`speak --list`): `kitchen`, `bedroom`,
  `gym`, `garage`, `entryway`, `office bathroom`, `hallway bathroom`, `master bath` work; a bare `office`
  matches several on its own, so the area map below sends `office` to the office display. Which room,
  when no tag names one, and satellites: "Which room" below (MTD-ulvi2n).

Decisions (MVP): tags instead of a new task field (no schema change, visible in the app, settable from
`todo add --tag`); the existing task route instead of a new `/api/give_to_claude`; push always, speech
only with an explicit room; quiet hours as a fixed window, no presence check yet.

Test (no speaker before 09:00; a real Claude run, a few cents of quota, one phone push):

```sh
TOK=$(cat /home/you/homeassistant/ha_token.txt)
curl -s -X POST -H "Authorization: Bearer $TOK" -H 'content-type: application/json' \
  -d '{"request": "ZZ test give_to_claude: reply with just the word ok", "room": "kitchen"}' \
  'http://192.168.1.40:8123/api/services/script/give_to_claude?return_response'
journalctl --user --since -5min -o cat | grep 'voice reply'
```

Verified 2026-11-19 06:17: task 800q made by the script, Claude answered "ok" in 16 s, the push went out,
and the journal shows `voice reply: {"room": "kitchen", "spoke": false, "why": "quiet hours 21:00-09:00"}`.
Not yet heard out loud (quiet hours at build time); the speak skill itself is verified on the kitchen display.


## Which room: presence, satellites, quiet hours, ask_question (MTD-ulvi2n, 2026-11-19)

`voicereply.reply()` runs after the phone push of every finished or handed-back Claude task tagged
`voice-reply` or `speak:<room>`. In order:

1. **Quiet hours** (`speak_quiet`, 21:00-09:00 local): never speaks. The push is the record.
2. **Presence:** one HA template call (`voicereply.house()`): `person.alex`, every motion/occupancy/presence
   `binary_sensor` that has an area, every `assist_satellite`, the area list. Alex not `home`: no speech.
   HA unreachable: an explicit `speak:<room>` still goes to the speak skill (the old behaviour); no room, push only.
3. **Room:** the task's `speak:<room>` tag; else (for `voice-reply`, `speak_auto` on by default) the area
   with motion now, or the most recent motion in the last `speak_presence_min` (10) minutes. Today that
   is the MotionAware sensors in Bedroom, Kitchen, Living and Office. No recent motion: push only.
4. **Device:** an available `assist_satellite` in that area gets `assist_satellite.announce`; otherwise the
   area's Google speaker via the speak skill (volume `speak_volume`, 0.3). Area -> speaker is
   `voicereply.ROOMS`, overridable per area with dispatch.json `speak_rooms` (`{"living": "media_player.soundbar_2"}`;
   `""` means no speaker): bedroom -> bedroom speaker, kitchen -> kitchen display, office -> office display
   (`media_player.nesthub1689`), gym, the bathrooms; Living has no speaker (TV and soundbar only).
5. **ask_question:** a run handed back to Alex (`needs-alex`, a question) whose room has a satellite is
   *asked* there instead of announced: `assist_satellite.ask_question` (no fixed answers, so the raw
   sentence comes back) in a transient user unit `magictodo-voice-ask-<task>-<pid>`
   (`python -m magictodo.voicereply ask TASK SATELLITE TEXT`), and the words he says go to the task as
   `todo reply <task> "(said aloud on <satellite>) <answer>"`, which continues the same Claude session.
   No answer: nothing happens; the push's Reply button still works. Nest speakers have no mic for this, so
   on them a hand-back is only announced.

**The satellite that heard him:** the HA conversation agent (`magictodo_conversation` 0.2.0) now sends
`satellite_id` and `device_id` with each sentence to `POST /api/voice` (also `{"room"}`; CLI
`todo voice --room R | --device ID`). The server looks up that device's HA area (`voicereply.area_of`) and tells
the claude -p that a task it hands to Claude also gets `--tag speak:<room>`. The phone and watch have no
area, so their requests route by presence instead.

Check what it would do right now (no speech): `venv/bin/python -m magictodo.voicereply where [speak:<room>]`
prints e.g. `{"room": "Bedroom", "area": "bedroom", "via": "presence", "speaker": "bedroom"}`.
Each real decision is logged as `voice reply: {...}` in the run unit's journal (room, via, speaker or
satellite, spoke, why).

Decisions (MVP, iterate later):
- **Presence = most recent motion.** Simple and live today; it can be fooled by someone else moving
  (Jordan, the housekeeper). The FP2 presence sensor has no area in HA, so it is ignored until it gets one.
- **Away = silent**, even with an explicit room: nobody would hear it.
- **A voice task with no room is now spoken where he is** (it was push only). `speak_auto: false` in
  dispatch.json turns that off.
- **Satellite first** in a room that has one; a satellite that is unavailable is skipped for the speaker.
- **ask_question runs detached** (systemd-run) so a settle never waits on a person answering.
- **Untested on hardware:** there is no Assist satellite yet (Voice PE, research ticket 4); announce and
  ask_question are covered by unit tests and HA's documented service shapes only. The component change
  needs an HA restart (not 21:00-09:00).


## HA agent tools (MTD-9zek73, 2026-11-19)

Four more HA scripts, beside `give_to_claude`, give any HA LLM conversation agent magic-todo and Claude as
tools. Each is exposed to Assist (`conversation`, set through the websocket `homeassistant/expose_entity`),
so HA turns its alias, description and fields into the tool schema and the script's `stop` response into the
tool result. All in `/home/you/homeassistant/scripts.yaml`, `mode: parallel`; changing them needs only
`script.reload` / `rest_command.reload`.

| Script | Fields | Calls | Returns |
|---|---|---|---|
| `todo_add_task` "Add to-do task" | `title`, `due`?, `every`?, `notes`? | `rest_command.magictodo_add_task` (new): `POST /api/tasks` | `{ok, task, due, message}` |
| `todo_complete_task` "Complete to-do task" | `task` (title words or id) | `rest_command.magictodo_done`: `POST /api/tasks/<name>/done` | `{ok, task, candidates, message}`; several matches: `candidates` and "Ask which one." |
| `todo_list_due` "List due to-do tasks" | none | `rest_command.magictodo_summary`: `GET /api/summary` | `{ok, due, overdue, tasks: [{id, title, due, context}], message}` |
| `ask_claude` "Ask Claude" | `question` | `rest_command.magictodo_voice` (new, 120 s timeout): `POST /api/voice` | `{ok, answer}`: HA's matcher, else `claude -p` with todo + ha (about 3-10 s) |
| `give_to_claude` (above) | `request`, `room`? | `POST /api/tasks` assigned to Claude | `{ok, task, message}`; the answer comes later |

All writes carry `x-todo-source: ha`. No new API routes (nothing new for `test_parity.py`). Name matching in
`todo_complete_task` is the CLI's: a fragment matching one open task completes it.

Loop guard: `ask_claude` starts `claude -p` through `/api/voice`, and that claude reaches HA through
`bin/ha`, so `ha call ... ask_claude` is refused inside a voice session (`MAGICTODO_IN_VOICE`,
`voice.ha_cli`, `tests/test_voice.py`).

Decisions (MVP, iterate later):
- **HA scripts, not an MCP server.** Scripts are reload-only, need no new service or config entry, and reach
  every consumer at once: an HA LLM agent's tool list, and HA's own MCP server (`mcp_server` integration,
  `/api/mcp`, which serves the Assist API including exposed scripts) if that is ever added. A separate
  magic-todo MCP server would duplicate `bin/todo`, which every Claude Code session already has.
- **Who uses them today:** no HA LLM agent is installed (HA's agent is `conversation.claude`, our own
  `claude -p`, which uses `bin/todo` directly), so these are ready for when one is: HA's Anthropic, OpenAI or
  Google integration, or Claude Code / claude.ai through HA's MCP server. They also work from automations,
  dashboards and `?return_response` REST calls.
- **Tool set:** the research doc's list (add, complete, query due) plus `ask_claude` as the quick, synchronous
  path to "other Claude skills" (anything `claude -p` can do in seconds); `give_to_claude` remains the path to a
  full Claude session with every skill. No per-skill tools (Gmail, calendar...): those need a full session.
- **Not exposed to Google Assistant** (`cloud.google_assistant`): Google can't fill script fields.

Test (no microphone; the add/complete pair makes and completes a `ZZ test` task, archive it after since it
repeats; `ask_claude` spends a few cents of quota):

```sh
TOK=$(cat /home/you/homeassistant/ha_token.txt); H=http://192.168.1.40:8123
call(){ curl -s -X POST -H "Authorization: Bearer $TOK" -H 'content-type: application/json' -d "$2" \
  "$H/api/services/script/$1?return_response" | python3 -c 'import json,sys;print(json.load(sys.stdin)["service_response"])'; }
call todo_list_due '{}'
call todo_add_task '{"title": "ZZ test agent tool add", "due": "tomorrow", "every": "3w"}'
call todo_complete_task '{"task": "ZZ test agent tool"}'
call ask_claude '{"question": "how many tasks are assigned to Claude right now"}'
```

Verified 2026-11-19 06:45: list_due gave the 6 due tasks; add made fxv5 (due 2026-11-20, every 3w); complete
said "Done: ZZ test agent tool add. Next due 2026-12-10."; an unknown name gave "Not done: no task matches
..."; ask_claude answered in 8.3 s; all five scripts show `{'conversation': True}` in
`homeassistant/expose_entity/list`.
