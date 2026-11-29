# Voice assistant research: Claude as the brain behind Alex's speakers

Researched 2026-11-15. Web research only; nothing on the live HA was touched. Items marked (unverified) rest on one source or on my inference. Product prices and HA feature lists change quickly; anything older than about mid-2026 may be outdated.

## TL;DR / recommendation

- The Google Nest speakers and displays cannot run a different assistant. They run Google Assistant, which is being replaced by Gemini for Home, and Google has no third-party-assistant slot. "Hey Google, talk to X" (Conversational Actions) was shut down in June 2023 and was not replaced.
- So the real choice is: (A) keep the Google hardware and augment it (routines/scripts, phone and watch Assist), or (B) put Home Assistant voice hardware in the rooms that matter and let Google keep the rest.
- The brain is easy: HA's official Anthropic integration (conversation agent, tool use over exposed entities, optional web search, prompt caching) works in HA Container with just an API key. No add-ons needed. For open-ended work, add one HA script exposed to the LLM as a tool, `give_to_claude`, that POSTs to magic-todo (task assigned to `claude`), and have magic-todo speak the result back later via `tts.speak` on the room's speaker or a phone notification.
- Staged plan: (0) Anthropic integration plus Assist on the phone and watch, zero hardware, about $0-5/month. (1) One Home Assistant Voice Preview Edition ($59-69) in the kitchen or office to test the real experience. (2) If it works, add satellites room by room; keep the Nests as TTS/media output. (3) Optional: local STT (faster-whisper on the 1080 Ti), local-first routing, richer tools.
- Biggest uncertainty: how good far-field pickup and the "feel" of the preview hardware is versus a Nest. That needs Alex's ears, which is why step 1 is a single unit.

## 1. Can the Google speakers run a non-Google assistant?

No.
- Gemini for Home replaces Google Assistant on eligible Nest speakers, displays, cameras and doorbells. US early access began 2025-10-28, wider rollout through 2026, and once a home moves it cannot go back ([Gadgeteer](https://the-gadgeteer.com/2026/06/23/gemini-for-home-replaces-google-assistant/), [9to5Google](https://9to5google.com/2025/10/28/gemini-for-home-voice-assistant-preview/)). Gemini Live (conversational mode) needs Google Home Premium and only some models qualify; sources disagree on which, so check Google's list.
- "Hey Google, talk to Home Assistant" style conversations (Dialogflow / Conversational Actions) ended 2023-06-13; smart-home Direct Actions (what Nabu Casa's Google Assistant link uses) kept working ([Google sunset FAQ](https://developers.google.com/assistant/ca-sunset/faq), [HA forum](https://community.home-assistant.io/t/google-home-home-assistant-will-it-still-work-when-google-sunsets-the-conversational-actions/513339)).
- I found no Google documentation of a third-party-assistant or "ask X" extension point for Gemini for Home. Gemini has Google-built extensions only; there is no public API to route a spoken sentence to your own backend (unverified negative: absence in search, not proof). Early Gemini for Home reports include broken routines and trouble with room/group names ([PCWorld](https://www.pcworld.com/article/2955156/google-warns-of-rough-edges-as-gemini-for-home-arrives.html)); a 2026 update reportedly improved speed and combined commands ([Android Authority](https://androidauthority.com/google-home-gemini-upgrades-september-2026-3706505)).
- Practical consequence: the only handoff left is the one Alex has: "Hey Google, activate <script>" exposed through Nabu Casa. It is a fixed phrase, no free-text argument, and HA does not know which speaker heard it. Gemini migration may change how reliably custom routine phrases match (some reports of broken phrases); re-test after any account migration.

## 2. Augment paths (keep the Google hardware)

1. **Routines / exposed scripts.** Already working. Good for a handful of fixed commands ("activate ask Claude"), e.g. a script that starts an HA Assist conversation on the phone or runs a canned task. Cannot carry free text. Cheap but a dead end for open-ended requests.
2. **Phone: HA as default assistant.** Companion app, Settings > Companion app > Assist for Android > Set as default; then power-button/hold-home invokes HA Assist with the chosen pipeline (the Claude one) ([HA docs](https://www.home-assistant.io/docs/assist/android)). Pixel 8 works for this. Needs Alex's hands once.
3. **Pixel Watch: HA Assist tile, complication, or default digital assistant**; crown/long-press opens Assist ([HA docs](https://www.home-assistant.io/docs/assist/android), [companion docs](https://companion.home-assistant.io/docs/wear-os/)). Docs were written for Wear OS 4; steps vary by version. This is probably the best augment: the watch is always on Alex, mic is close, and the answer is on the wrist or phone.
4. **Nest speakers as output only.** The casts are already HA media_players, so `tts.speak` / `tts.cloud_say` with `media_player_entity_id` can announce results. Also notify the phone. Caveat: a TTS push interrupts music and resumes poorly on some casts (unverified here; test).
5. **Reality check.** Augmenting never gives Claude the microphone on the speakers. If "talk to Claude from the kitchen Hub" is the goal, only path 3 achieves it.

## 3. Replace paths (HA voice hardware)

| Option | Cost (USD, approx.) | Notes |
|---|---|---|
| Home Assistant Voice Preview Edition (PE) | $59-69 MSRP ([HA](https://www.home-assistant.io/voice-pe)) | XMOS XU316 dual mics with echo cancel/noise suppression, on-device microWakeWord, LED ring, mute switch, 3.5mm out. Small speaker "not optimized for music". Still labeled Preview. Wake words: "Okay Nabu", "Hey Jarvis", "Hey Mycroft"; custom wake words not officially supported (community threads on custom microWakeWord models exist in 2026, unverified). |
| FutureProofHomes Satellite1 | roughly $100-150 for kits (unverified, current price not found) | Same ESP32-S3 + XMOS class; DIY/3D-printed, more modular. Community says Voice PE wakes more reliably, about 4 m ([comparison thread](https://community.home-assistant.io/t/voice-satellite-comparison-ha-voice-pe-vs-futureproofhomes-satellite1-vs-seeed-respeaker-xvf3800/1026509)). |
| M5Stack Atom Echo | about $13 | Works as ESPHome voice satellite but weak mic and speaker; fine for a closet or testing, poor against a Nest. Reports of it not showing as a target for `start_conversation` ([forum](https://community.home-assistant.io/t/2025-4-cant-start-conversation-with-atom-echo/873052)). |
| Wyoming satellite on Raspberry Pi | $50-100 with a good mic array (ReSpeaker etc.) | Flexible, runs in Docker/systemd, wake word runs on the Pi or on the server via openWakeWord. More tinkering, no XMOS-quality processing unless you buy it. |
| Browser/phone as satellite (community "voice satellite" cards, wall tablets) | $0 on existing devices | Peyanski's comparison covers this ([article](https://peyanski.com/browser-home-assistant-voice-satellite-vs-voice-pe/)); mic quality varies. |

Feature notes:
- **Mic quality vs Nest:** no measured head-to-head found. XMOS-based units are widely praised against cheap boards; Nest still likely wins on far-field in noisy rooms and on speaker/music quality. Expect Voice PE to be good, not equal (unverified).
- **Wake word:** on-device microWakeWord (low CPU, instant); server-side openWakeWord needs a Wyoming container.
- **Continued conversation:** added in Voice PE firmware for agents that support it ([forum](https://community.home-assistant.io/t/what-is-continued-conversation-for-voice-assistant-pe/864058)); an LLM agent (Anthropic) is the intended use.
- **Announce / ask_question:** `assist_satellite.announce`, `assist_satellite.start_conversation` and `assist_satellite.ask_question` (added 2025.7) exist ([docs](https://www.home-assistant.io/actions/assist_satellite.ask_question/), [2025.7 notes](https://www.home-assistant.io/blog/2025/07/02/release-20257/)). `ask_question` matches answers against a predefined list; `start_conversation` needs a pipeline whose agent is an LLM. Forum reports are mixed on reliability, so test on the target hardware. This is how Claude can speak a result into a room and listen for a reply.
- **Music/media:** Voice PE does not play music well; pair it with Music Assistant and the 3.5mm out, or keep the Nest for music and use the PE for voice only. Asking HA to play music on a Nest works through cast media_players but is clunkier than Google's native music control.
- **Realistic mix:** satellites in 1-2 rooms plus Nests untouched. Full replacement across 15 devices would cost about $500-1000 and lose multiroom audio, which is not worth it.

## 4. The Claude brain

### Official Anthropic integration
[Docs](https://www.home-assistant.io/integrations/anthropic/). Added in 2024.9; works in HA Container (cloud API, no add-on).
- Provides `conversation` and `ai_task` entities; usable in Assist pipelines and via `conversation.process` / `ai_task.generate_data` in scripts.
- Controls only entities exposed to Assist (Device control tool set). Tool search can load tools on demand. Optional server-side web search, web fetch and code execution (separately billed). Thinking: disabled, enabled with budget, or adaptive. Model, max tokens selectable.
- Prompt caching: system prompt + tools, or full; cache reads 0.1x, writes 1.25x, 5-minute TTL. Helps multi-turn; can cost more for single-turn use.
- MCP: the page says the integration itself does not use MCP connectors (listed as unsupported/beta). To add tools, use HA's own LLM API selection (tools = HA scripts and the Assist API) and the separate `mcp` client integration (below).
- "Prefer handling commands locally": this is a pipeline option in Settings > Voice assistants, not an Anthropic option. When on, HA's built-in intents ("turn off the kitchen light") run first and the LLM is only called on a miss, which is the key latency and cost saver ([HA personality docs](https://www.home-assistant.io/voice_control/assist_create_open_ai_personality/)). Enable it.
- Pricing: the newest model is Haiku 5.5 (pick it in the integration; its price was not checked). The older Haiku 4.5 is $1/M input and $5/M output ([Anthropic](https://www.anthropic.com/claude/haiku), verify on the pricing page; Sonnet-class costs about 3x). HA sends the exposed-entity list plus tools each call, so a request is about 2-6k input tokens. Rough: Haiku about $0.003-0.01 per request, so 30 LLM requests/day is about $3-9/month; Sonnet about 3x. Expose few entities to keep this down. These are my estimates, not measured; the Anthropic console shows real usage.
- Latency: no solid published Claude-in-HA numbers found. Expect 1-3 s for a Haiku tool call plus STT/TTS time (see section 5). Thinking and web search add seconds; keep them off for the voice agent.
- Commercial Terms apply to API use; a Claude Max subscription does not cover it. There are community integrations that use Claude subscription OAuth (e.g. "ai-subscription-assist"); gray area, not recommended.

### MCP in both directions
- **HA MCP server** ([docs](https://www.home-assistant.io/integrations/mcp_server/)): exposes HA's LLM APIs at `/api/mcp` over OAuth 2.0/PKCE (admin account needed for the full "Home Assistant" tool set; "Device control" matches Assist's exposed entities). Claude Code needs HTTPS reachability, which the Nabu Casa URL or the tailnet provides. This lets Claude Code sessions on the desktop control the house. It is the reverse direction from voice.
- **HA MCP client (`mcp` integration)**: lets the HA conversation agent call tools from other MCP servers. A local MCP server in front of magic-todo (or Gmail/Calendar skills) could expose them to the voice agent. Simpler and safer to start with HA scripts.
- Community: [ha-mcp](https://community.home-assistant.io/t/brand-new-claude-ai-chatgpt-integration-ha-mcp/937847) (homeassistant-ai/ha-mcp, add-on or standalone; runs without add-ons via pip/docker), [tevonsb/homeassistant-mcp](https://github.com/tevonsb/homeassistant-mcp). With the official MCP server these are optional.

### Extra tools for the agent
Any HA script exposed to Assist becomes an LLM tool; its name, description and fields (selectors) are the tool schema. That is the cleanest way to give Claude "all his things": one script per capability (e.g. `add_todo`, `check_calendar` via a REST command, `ask_claude_code`).

### Handing work to Claude Code
Design (nothing built):
1. Script `give_to_claude` with a `request` text field and an optional `room` (inferred from the satellite's area, which HA does know for ESPHome satellites, unlike Google). The agent prompt says: "For anything needing research, files, email, calendar, phone calls, or more than a few seconds, call give_to_claude and tell the user it's started."
2. The script uses `rest_command` to POST to the magic-todo API (task assigned to `claude`, with metadata `reply_to: {kind: "tts", satellite_or_media_player}`). Existing `/api/say` capture shows the pattern.
3. When the dispatched session finishes, magic-todo calls an HA webhook or REST service: `assist_satellite.announce` (short result, spoken by the satellite) or `tts.speak` on a Nest (cast) or a `notify.mobile_app_pixel_8` notification for long output. For a clarifying question mid-job, `assist_satellite.ask_question` or `start_conversation` can ask and route the answer back as a reply to the task (feasibility depends on reliability above).
4. Quiet hours / presence checks so it never speaks at night (coffee maker alarm hours, bedroom).
- Existing projects: I found no mature bridge from Assist to Claude Code / Agent SDK. A forum thread ([Claude Code with HA Code and Voice](https://community.home-assistant.io/t/claude-code-integration-with-ha-code-and-voice-channel/941896)) has one user with a private Voice PE to Claude-session bridge (no code shared) and a proposed chain Whisper > Assist > webhook > agentapi > Claude Code. Other repos run Claude Code inside HA as an add-on ([dkmaker/hass-claude-code](https://github.com/dkmaker/hass-claude-code), robsonfelix add-on) but that is for editing HA config, not voice. magic-todo already is the better bridge.

## 5. STT / TTS

| Stage | Option | Latency / quality | Notes |
|---|---|---|---|
| STT | Nabu Casa cloud | about 1 s, good accuracy | Current setup; no GPU/work; audio goes to Nabu Casa (Azure) |
| STT | faster-whisper (wyoming-faster-whisper, docker, GPU) on 1080 Ti | well under 1 s for short phrases with large-v3/medium (inference from the GPU, not measured here) | Best accuracy for free-form speech; needs the CUDA image and a Wyoming connection. A guide mentions a 2026.1 STT-lag regression (HA issue #160534, unverified); check the pipeline debug view timings |
| STT | Speech-to-Phrase | about 150 ms on Pi 5, under 1 s on Pi 4 ([HA](https://home-assistant.io/blog/2025/02/13/voice-chapter-9-speech-to-phrase)) | Home-control only; "not for LLMs", no free text. Not suitable for a Claude agent. |
| TTS | Nabu Casa cloud TTS | fast, decent voices, streaming | Current; fine to start |
| TTS | Piper (docker, CPU) | fast, robotic-ish, free | Local; GPU not needed |
| TTS | ElevenLabs / other cloud via HA integrations | best quality, 0.5-1.5 s extra, per-char cost | Only if voice quality matters; keep Nabu Casa for short confirmations |

Targets: wake word to first spoken word about 2-4 s for a Claude (Haiku) tool call with cloud STT/TTS; under 1 s for locally handled intents. No benchmark found; measure with the Assist pipeline debug view. Newer HA versions stream the LLM output to TTS, which helps first-word latency (I did not verify for 2025.12 specifically).
Recommendation: keep Nabu Casa STT/TTS first (zero work), move STT to local faster-whisper only if privacy or lag demands it.

## 6. Staged plan

**Stage 0 (an evening, about $0-10/mo, needs Alex's hands for the phone):** add the Anthropic integration (the newest Haiku (Haiku 5.5 now), thinking off, caching on, "prefer handling commands locally" on, modest exposed entity set), create a second Assist pipeline "Claude", add `give_to_claude`. Test in the HA web UI, then set the phone and watch default assistant (Alex taps).
**Stage 1 (about $60-70, Alex buys and speaks tests):** one Voice PE in the kitchen or office. Judge mic, wake word, continued conversation, announce.
**Stage 2 (about $60 per room):** add satellites where it earns its keep; wire result announcements (satellite or Nest TTS) from magic-todo; optionally local faster-whisper in docker.
**Stage 3 (optional):** Nest-less rooms, custom wake word ("Hey Claude" via microWakeWord training, effort uncertain), MCP client tools, ElevenLabs voice.
What needs Alex: buying hardware, flashing/placing devices, phone and watch assistant settings, speaking tests, and approving the Anthropic API key and its monthly budget. Restarting HA is off-limits 21:00-09:00 (coffee maker alarm); config changes should reload where possible.

### Follow-up tickets (one session each)
1. **Add Anthropic integration and a "Claude" Assist pipeline.** API key in HA, newest Haiku (5.5), local-first on, exposed-entity audit, log cost per request.
2. **Build `give_to_claude` script and magic-todo reply-to-voice path.** HA rest_command to the task API plus a magic-todo hook that calls `tts.speak` / `notify` on completion; quiet hours.
   Built 2026-11-19 (MTD-wckvgg): docs/voice.md "give_to_claude".
3. **Phone and watch Assist setup guide plus test.** Default assistant on Pixel 8 and Pixel Watch, pipeline selection; `Ask Alex:` for the hands-on steps.
4. **Evaluate Voice PE: buy, flash, compare.** `Ask Alex:` to purchase one; then a test checklist (wake range, noise, continued conversation, announce, ask_question) and a decision note.
5. **Result-announce routing.** Map rooms to satellites/Nests, presence and quiet-hour rules, fallback to phone notification; use `assist_satellite.announce` and `ask_question` for mid-task questions.
   Built 2026-11-19 (MTD-ulvi2n): docs/voice.md "Which room".
6. **Local STT/TTS containers.** wyoming-faster-whisper (GPU) and Piper via docker compose beside HA, compare latency with Nabu Casa using the pipeline debug view.
   Not built (MTD-qon60s, blocked 2026-11-19): voice is parked (Alex, 2026-11-16) and metrics.db shows no
   HA-sourced `/api/capture` since; this section's own call is to keep Nabu Casa until privacy or lag
   demands local STT, and a resident whisper model would hold VRAM the transcribe-audio skill shares.
   Reopen when Alex uses HA voice again or complains about its lag.
7. **Expose magic-todo and other skills as HA tools.** One script per capability (add/complete task, query due), or a small MCP server consumed by the HA `mcp` integration.
   Built 2026-11-19 (MTD-9zek73) as HA scripts, no MCP server: docs/voice.md "HA agent tools".
8. **Google routine cleanup after Gemini for Home migration.** Re-test "Hey Google, activate ..." phrases and Nabu Casa exposure; document what still works. Checked 2026-11-19 without speaking (MTD-4xzx88): link and exposure fine, phrase worked by voice 2026-11-15; docs/voice.md "Google/Gemini check".

## Sources
- Gemini for Home replaces Assistant: https://the-gadgeteer.com/2026/06/23/gemini-for-home-replaces-google-assistant/
- Gemini for Home preview: https://9to5google.com/2025/10/28/gemini-for-home-voice-assistant-preview/
- Google warns of rough edges: https://www.pcworld.com/article/2955156/google-warns-of-rough-edges-as-gemini-for-home-arrives.html
- Gemini home upgrades 2026: https://androidauthority.com/google-home-gemini-upgrades-september-2026-3706505
- Conversational Actions sunset: https://developers.google.com/assistant/ca-sunset/faq
- HA forum on sunset: https://community.home-assistant.io/t/google-home-home-assistant-will-it-still-work-when-google-sunsets-the-conversational-actions/513339
- HA Anthropic integration: https://www.home-assistant.io/integrations/anthropic/
- HA MCP server: https://www.home-assistant.io/integrations/mcp_server/
- HA personality / local-first: https://www.home-assistant.io/voice_control/assist_create_open_ai_personality/
- Voice PE: https://www.home-assistant.io/voice-pe
- Satellite comparison: https://community.home-assistant.io/t/voice-satellite-comparison-ha-voice-pe-vs-futureproofhomes-satellite1-vs-seeed-respeaker-xvf3800/1026509
- Browser satellite vs PE: https://peyanski.com/browser-home-assistant-voice-satellite-vs-voice-pe/
- ask_question: https://www.home-assistant.io/actions/assist_satellite.ask_question/
- start_conversation: https://www.home-assistant.io/actions/assist_satellite.start_conversation/
- 2025.7 release: https://www.home-assistant.io/blog/2025/07/02/release-20257/
- Continued conversation: https://community.home-assistant.io/t/what-is-continued-conversation-for-voice-assistant-pe/864058
- Atom Echo issue: https://community.home-assistant.io/t/2025-4-cant-start-conversation-with-atom-echo/873052
- Assist on Android / Wear OS: https://www.home-assistant.io/docs/assist/android and https://companion.home-assistant.io/docs/wear-os/
- Speech-to-Phrase: https://home-assistant.io/blog/2025/02/13/voice-chapter-9-speech-to-phrase
- Claude Code + HA voice thread: https://community.home-assistant.io/t/claude-code-integration-with-ha-code-and-voice-channel/941896
- ha-mcp: https://community.home-assistant.io/t/brand-new-claude-ai-chatgpt-integration-ha-mcp/937847
- hass-claude-code: https://github.com/dkmaker/hass-claude-code
- Haiku 4.5 pricing: https://www.anthropic.com/claude/haiku


## Free text through Google: the Keep Claude list

Verified 2026-11-15. Routines can't carry free text, but "Hey Google, add <anything> to my Claude list"
adds that text as a line in the Keep checklist `Claude`. `bin/todo-voice` (README "Voice commands from the
Keep Claude list") picks it up within about 5 s, asks HA's own matcher, else `claude -p` (sonnet, plan
quota), ticks the line, and pushes the result to the phone. Measured (command to ticked line, excluding
Google's own delay and Keep sync): HA path 0.1-0.3 s; claude path about 5 s ("how many open tasks are
assigned to Claude", 4 turns). Log: `~/.local/share/magic-todo/voice.jsonl`.

Caveats: HA's matcher is eager and can misread questions as commands: "is the office light on" was
matched as "turn on the lights" and switched the light ON. Questions starting "is/are/what" are a known
risk; if it bites, send those straight to claude (ticket filed). Speaker replies are wired but off
(`MAGICTODO_VOICE_SPEAK=1`, speak skill). Lines are claimed before acting, so a crash loses a command rather
than repeating it.
