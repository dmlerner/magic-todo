# Chat with Claude from the watch (todo 4xk5, 2026-11-16)

Alex's words, dictated on the watch: "Can we figure out a way for me to have a chat with my Claude through this
kind of interface on the watch, like if I opened a chat in magic to-do list directly. It would even be
interesting if it's real time audio, but I would like all the options."

A watch chat is an ordinary magic-todo chat (`docs/chat.md`): same task, same folder rules, same `claude`
session, also readable and continued in the app. Only the way in and the way out differ.

## The options, from cheapest to most real-time

| # | What | Typing / talking | Hearing the answer | Latency per turn | State |
|---|---|---|---|---|---|
| 1 | **Notification chat**: every answer arrives as a notification, Reply by voice from it | voice into the Reply box | read on the watch | `claude -p` turn, ~10-60 s | **built** (server) |
| 2 | **Chats screen in the watch To-do app** (and its own tile, 2026-11-22): the thread on the wrist, Reply, Type, New chat, Read aloud | voice or keyboard | read, or spoken by the watch's own TTS (Answers setting, speed 0.75-2×) | same | **built**, on the watch since 2026-11-16; the phone app needs a reinstall to pass chats through (todo q50m) |
| 3 | **Walkie-talkie**: hold to talk, the answer is spoken | your voice, recorded | watch speaker or Bluetooth earbuds | ~8-17 s (whisper 0.7 s + `claude` turn + TTS) | **built** 2026-11-19 (MTD-nrvijn); needs the phone and watch apps reinstalled |
| 4 | **Real-time voice**: open mic, talk back and forth, interrupt it | open mic with voice detection | streamed speech, sentence by sentence | ~2-3 s to the first words for a plain answer | ticket, after 3 |
| 5 | HA Assist on the watch with a Claude conversation agent | HA Wear app's Assist | text on the watch | a few seconds | parked (MTD-vgtr9i) |
| 6 | Phone-number voice agent (call a number from the watch, an AI voice agent answers) | a phone call | the call | real time | not planned: costs per minute and needs a public endpoint (Ask Alex first) |
| 7 | The Claude phone app's own voice mode, through earbuds | voice | voice | real time | nothing to build; it doesn't know his to-do list, projects or tools |

Recommendation: 1 and 2 now (done); 3 next (done) (most of 4's parts, a few days' work, and a real use on walks);
4 only if 3 gets used. 5 and 6 stay parked.

## 1. Notification chat (built)

- **Start**: the watch's capture screen has a Chat choice (part of option 2), or any chat in the app.
- **"Wrist" chats.** A chat started from the watch (source `watch`), or answered from a notification's Reply
  (source `ha`, HA's `rest_command.magictodo_reply`), gets `chat.wrist: true`
  (`chat.wrist_meta`, set in `chat.create` and `runs.reply`). A reply from the app or the CLI clears it: he is
  watching the screen again.
- **Push every turn** (`dispatch.finish_chat`): a wrist chat pushes every answer however short (an app chat
  only pushes turns over `chat_push_after_s`), with the whole answer as the text (`chat.wrist_text`: Markdown
  marks dropped, lines kept, code as `[code]`, 1500 characters, since a push payload is small), titled
  `Claude: <chat title>`, with a **Reply** button (text input: on the watch that is the voice box) and Open.
  One notification per chat (tag `magictodo-chat-<id>`), replaced by the next answer.
- The Reply goes HA → `POST /api/tasks/<id>/reply` (source `ha`) → the same `--resume` turn as any reply.
- Incognito chats never push (unchanged).

## 2. Chats screen in the watch app (built)

- **Data.** `GET /api/glance` carries `chats` (`chatsearch.for_watch`): the 4 newest open, non-incognito chats,
  each `{id, title, running, turns: [{w: "d"|"c", t}]}` with the last 6 messages, plain text, 700 characters
  each (about 10 KB). The phone pushes the glance to the watch as before (`/glance` Data Layer item).
- **Ops.** New watch op kind `chat` → `POST /api/chats {text}` (source `watch`, so the chat is a wrist chat);
  replies use the existing `reply` op. Both go through the phone's outbox, deduped by `X-Todo-Op`.
- **Screen** (`android/wear/.../ChatActivity.kt`): New chat (speak), then the chats; a thread with bubbles,
  crown scrolling, a working line while Claude answers, Reply (speak) and Read aloud (watch TTS); setting
  "Read answers aloud" speaks each new answer while the thread is open. While Claude is answering, the
  screen asks the phone for a fresh glance every ~5 s (the glance is never polled otherwise).
- **Ways in**: a "Chat with Claude" row at the top of the watch list; "Chat" on the capture confirm screen
  sends the spoken words as a new chat instead of a task.

## 3. Walkie-talkie (built 2026-11-19, MTD-nrvijn)

Hold a button on the watch, speak, let go; a few seconds later Claude's answer is spoken by the watch (its
speaker, or Bluetooth earbuds) and is also in the chat as text, readable in the app.

**How it flows**

1. **Watch** (`android/wear/.../WalkieTalkie.kt`, `ChatActivity.kt`): "Hold to talk" at the top of the Chats
   screen (a new chat) and in a thread (a reply). Holding records Opus in Ogg (mono, 16 kHz, 24 kbps,
   MediaRecorder; 2 minutes at most; under 0.6 s is a cancel), with a haptic tick at start and stop. The
   microphone permission is asked on the first press. The **tile** has a "Talk" chip: tiles can't be held, so it
   opens a tap-to-talk screen (recording starts at once, tap to send, as a new chat).
   A new chat's id is picked on the watch (`core/Walkie.kt`, the server's id alphabet), so the thread opens at
   once with a dim "Sending…" bubble.
2. **Watch → phone**: the file goes over a Data Layer `ChannelClient` channel `/voice/<chat id>/<op id>`.
3. **Phone** (`android/mobile/.../WatchVoice.kt`): stores it in `filesDir/voice-outbox/` and uploads it to
   `POST /api/chats/<id>/voice` (source `watch`, `X-Todo-Op` = the op id, so a retry is never sent twice).
   Network down: the file waits and `SendWorker` retries it with the outbox. Sent: the watch gets a fresh
   glance. Refused (400, e.g. nothing heard): the file is dropped and the watch is told (`/voice-result`) and
   says so.
4. **Server** (`magictodo/voicechat.py`): Whisper large-v3 transcribes it in the warm worker (`bin/todo-whisper`,
   systemd `todo-whisper.service`, the shared `~/.venvs/whisper` venv, a Unix socket in the state dir; one
   model on the 1080 Ti, ~1.5 GB, int8). If the worker is down the same script runs cold (~17 s). The text
   becomes Alex's message: a reply when the id is a chat, else a new chat with that id, made a wrist chat
   (source `watch`). The recording is kept as the message's file, labelled "Voice message".
5. **Prompt** (`chat.file_lines`, `chat.SPOKEN`): instead of "transcribe these recordings", Claude is told the
   words are a Whisper transcript of the recording (a word may be misheard) and that he will hear the answer:
   two or three short spoken sentences, no Markdown, lists, code, links or task ids unless asked.
6. **Hearing it**: after sending, the watch speaks that chat's next answer with its own TTS, whatever the
   "Read answers aloud" setting, and polls the glance every 2 s (not 5) until it comes (3 minutes at most).
   The thread keeps the screen on while it waits, so a dropped wrist doesn't pause it.

**Design calls (Claude's, 2026-11-19)**

- **Whisper in a warm worker, not per request.** Cold load is ~17 s; warm, a 2-3 s question is text in 0.6-0.8 s
  (measured). The worker holds ~1.5 GB of GPU memory all the time; the card has 11 GB and was using ~1 GB.
- **English forced** (`voicechat.LANGUAGE`): short clips mis-detect their language, and Alex talks to it in
  English. A spellings prompt (`voicechat.PROMPT`) nudges Claude, Pebble, magic to-do.
- **New walkie chats are not routed** (`chat.voice`, `dispatch.needs_route`): the router's Claude call took 7 s of
  a measured 20 s first turn. They run where an unrouted chat runs (scratch); Claude can still read any project.
  A walkie *reply* in an existing chat keeps that chat's folder.
- **New walkie chats run on Sonnet** (`voice_model` in `dispatch.json`, default `sonnet`; `""` = the default model;
  `todo model <chat> default` for one chat). The same spoken first turn, timed 2026-11-19: 23 s on the default
  model, 11 s on Sonnet. A spoken status answer doesn't need the bigger model; a reply keeps the chat's model.
- **The watch's own TTS speaks**, no server TTS: no audio to send back, and earbuds work as they do for
  Read aloud. Piper on the server stays the fallback if the voice turns out too robotic.
- **One route for new and reply** (`/api/chats/<id>/voice`), the id picked by the watch as the app does for a
  chat made offline; `todo chat --voice FILE [--to CHAT]` is its CLI twin (parity).
- Nothing heard → 400 and nothing is sent; the recording is not kept.

**Latency** (release to first spoken word; target under 15 s). Measured parts, 2026-11-19:
upload ~0.5 s (small Opus file) + Whisper 0.7 s + dispatch start <1 s + the `claude -p` turn (a "what's on my
list today" question, three quick `todo` reads, then the answer: 11 s on Sonnet, 12-23 s on the default model)
+ glance poll ≤2 s + phone→watch glance push ~1 s + TTS start ~0.5 s ≈ **about 15 s** for a question that needs
a lookup on Sonnet, less for one that doesn't. Before skipping the router a new chat was ~7 s more. The watch logs the real number (`adb logcat -s
walkie`: `release->first word N s`) and shows it under the answer ("spoken N s after you let go"); measuring it
on the real watch is the needs-watch re-check. Going under 15 s for lookups is option 4's job (a long-lived
`claude` per voice session: no start-up per turn, and the answer streamed sentence by sentence).

## Chat tile, answers and speed (todo wadh, 2026-11-22)

Alex, on the watch: "a watch tile that lets me have a chat with Claude as though I had opened it in magic to-do,
and an option to get my responses in writing versus spoken, and playback speed control."

- **Chat tile** "Chat with Claude" (`android/wear/.../ChatTileService.kt`), beside the "+ Speak" tile: the newest
  open chat (title and its last message, up to 3 lines; tap it to open that thread), a big **🎙 Talk** (the
  walkie-talkie's tap-to-talk, a new chat), **Type** (the watch keyboard, a new chat) and **Chats** (the list).
  Drawn from the glance's `chats`, redrawn whenever a glance lands (`WatchOps.surfaces`), so it shows a reply
  as soon as the phone passes it on. The "+ Speak" tile's Talk chip stays.
- **Answers** (`core/ChatVoice.kt` `AnswerMode`; a row in the watch settings and the dim line under a thread):
  *Spoken after I talk* (the default, the old behaviour: an answer to a walkie message is spoken, others not),
  *Always spoken* (the old "Read answers: on"; that setting carries over) or *Written* (never spoken by itself,
  not even after Talk; "Read aloud" still works). The walkie prompt (`chat.SPOKEN`) now says he may hear the answer
  or read it on the small screen: the same short plain answer suits both, so no per-message flag goes to the server.
- **Speed** (`SpeechSpeed`: 0.75×, 1×, 1.25×, 1.5×, 1.75×, 2×; the watch TTS `setSpeechRate`): "− 1× ＋" in every
  thread and a cycling row in settings. Changed while an answer is being read, the speech goes on at the new
  speed from the word it had reached (the engine's `onRangeStart` offset), not from the start.
- **Type** buttons also sit in the chats list ("⌨ Type a chat") and in a thread ("⌨ Type"), so a reply can be
  written instead of spoken without waiting for the recogniser to fail.

Design calls (Claude's): "my responses in writing versus spoken" read as Claude's answers to him (the Answers
setting), with Type covering his side; Talk on the tile starts a new chat (tap the preview, then Hold to talk,
to continue the newest one); the speed steps stop at 2× (watch TTS gets hard to follow past that).

## 4. Real-time voice (after 3, if 3 gets used)

- One long-lived `claude` process per voice session (`--input-format stream-json --output-format stream-json`,
  the same session id, so no start-up per turn), fed each finished utterance, its text streamed back.
- Audio streamed both ways over a WebSocket (watch → phone → server, or the phone alone with earbuds):
  voice-activity detection ends an utterance; whisper transcribes; each finished sentence of the answer goes
  to TTS and plays while the next is generated; talking over it stops playback (barge-in).
- Watch battery and the phone relay are the hard parts: a phone + earbuds client may come first.
- Everything still lands in the chat as text, so nothing said is lost.

**Parked 2026-11-19 (Claude's call, todo tzdd).** The backlog started MTD-2gt8cw the moment 3 closed, but
its gate is "3 gets used": at that point 3 was installed and no voice chat had been sent yet, and its delay
wasn't measured. The ticket is blocked with a `Parked` comment. The blocked-ticket review reopens it when
any of these holds: the walkie-talkie has been used on at least 5 separate days; Alex says its delay is too
slow or asks for a back-and-forth voice mode; or the measured delay for lookups is well over 15 s and he
keeps using it. A cheaper step that may come first is a long-lived `claude` per walkie chat. It removes
start-up from each turn without any audio streaming.

## Tickets

3 is MTD-nrvijn, 4 is MTD-2gt8cw (parked until 3 gets used); 5 is MTD-vgtr9i (parked); 6 needs Alex first (money, public endpoint).
