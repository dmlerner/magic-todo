# A coordinator per project: Anthropic's Projects vs what magic-todo does

Written 2026-11-14 for todo task w2ym. This doc covers what Anthropic shipped, how our dispatcher already
compares, what to adopt and in what order, effort and models, and third-party frameworks.

## What Anthropic announced

Claude Code **Projects** went into beta on 2026-09-17 (claude.ai/code, desktop and mobile; not the CLI).
Sources: [announcement](https://claude.com/blog/projects-redesigned),
[docs](https://code.claude.com/docs/en/claude-projects).

- **One coordinator per project.** A project is "one ongoing conversation where Claude coordinates a
  stream of related work". You send tasks, updates and loose thoughts, and Claude routes each one. A
  quick question is answered in place. New work goes to a new thread, or to an existing thread in the
  same area. Several unrelated tasks in one message become separate threads.
- **It is not one endless context.** "The conversation works from recent messages, recent threads, and
  project memory rather than its full history, so it keeps going for as long as the project runs." The
  coordinator is permanent in identity and memory, not in its context window. That matches your guess
  that compaction was involved, but the mechanism goes further: the coordinator works from a summary
  of recent state rather than compacting one long history. The coordinator "sees what threads report
  back, not every step they take".
- **Threads are full sessions.** Each has its own context. It works on its own branch, compacts on its
  own and reports back. A thread can still use subagents, loops and workflows inside itself.
- **Shared project memory.** Memory is a `MEMORY.md` index plus files, read by every thread and written
  by any thread or by the coordinator: decisions, pitfalls, corrections. Project instructions (up to
  16k characters) go to every thread. The repo's `CLAUDE.md` still applies.
- **The coordinator reviews and follows through.** It reviews outputs and assembles them. Threads watch
  their PRs and fix CI. The Overview groups threads as Ready for review, Waiting on you, Working,
  Landing, Idle or Resolved. Idle threads auto-resolve after a week. Threads continue on their own
  after a usage-limit reset.
- **Steering is by instruction, not hard setting.** You tell it "propose threads first", "at most two at
  a time" or "reuse threads for follow-ups". It saves these as memory, and they are preferences, not
  caps.
- **Defaults for model and effort:** Opus everywhere. **Threads run at high effort, the coordinator at
  low effort**, and both are configurable separately. The docs warn that this "draws on your plan
  fastest". After an hour of cache expiry a revived thread re-reads its whole history, so they advise
  starting a fresh thread for new work.

## What we already have

Our coordinator is code, not a model: `magictodo/dispatch.py` and `magictodo/runner.py`
(README "Claude jobs", "Routing").

| Anthropic Projects | magic-todo today |
|---|---|
| Coordinator conversation routes each message | Haiku router (`route.py`) picks the project folder for a new top-level task, once. Everything else is deterministic Python: gates, `max_parallel`, the pace brake, retries, quota waits. |
| Thread = full session, reports back | Run = one `claude -p` per task in the project folder. It streams every step to the DB and ends with a `STATUS:` line. |
| Steer a thread / Stop | App reply (`--resume`) and Stop: the same thing. |
| Overview (waiting on you, working, ...) | Claude tab: runs by state, `needs-alex` tag, Pebble `Ask Alex:` tickets. The same thing. |
| Project memory (`MEMORY.md` + files) | Mostly present. Runs in a project folder share Claude Code's auto memory for that path (`~/.claude/projects/<path>/memory/`), plus `CLAUDE.md`, Pebble tickets and task notes. Scratch runs each get their own memory, which is fine. |
| Project instructions | `CLAUDE.md` plus the dispatcher's prompt (`dispatch.PROMPT`). |
| Several threads in parallel per project | **Missing.** One run per folder (`busy_dirs`), and MTD-1873u6 is open for this. Parallelism comes only from subagents inside one 2-hour run. |
| Coordinator splits a goal into threads | **Missing.** A big task is one session that splits work into its own subagents and subtasks. |
| Coordinator reviews a thread's output | **Missing.** `STATUS: done` is trusted as-is. |
| Follow-up goes to the right existing thread | **Partly.** A reply goes to the run you reply on. A new thought becomes a new task and a fresh run, which the docs say is cheaper anyway. |
| Proactive check-ins and follow-through | **Partly.** Jobs, retries and usage-limit resume exist. Nothing picks a project back up once an `Ask Alex:` is answered. |
| Coordinator low effort, threads high | Python costs nothing. Routing is on Haiku. Workers ran at the model's settings effort (Opus 5.5: high). |

What we have is already about 70% of the product. The parts we lack are the coordinator's judgment:
splitting work, reviewing it, follow-through, and parallel threads inside one project.

## Recommendation: a coordinator turn, not a coordinator session

Build a per-project coordinator the way Anthropic actually built theirs. It should be **permanent in
memory and identity, and fresh in context**. Don't keep one `claude -p` session alive and keep
resuming it. Each resume after an hour re-reads everything, and that is the $15.89 reply problem that
`compact_window` was added for.

- **A coordinator turn** is a short `claude -p` run in the project folder, on Sonnet (or Opus) at
  **effort low**. Its input is a digest the dispatcher builds: the project's memory index, `pb ready`,
  the project's open Claude tasks and runs with their states and last results, and the event that woke
  it. It acts only through `bin/todo` and `pb`, then exits. It keeps no history of its own. Its log of
  decisions goes into a project memory file, the way Anthropic's "recent messages" do.
- **Events that wake it:**
  1. A new task is routed to the project. The coordinator decides whether to answer it inline, run it
     as one thread, or split it into subtasks assigned to Claude, each its own run.
  2. A run in the project ends `done`. The coordinator reviews the result against the task and either
     accepts it, sends it back with a reply, or files a follow-up.
  3. An `Ask Alex:` ticket is answered. It restarts the blocked work.
- **Planning goes to Fable as its own thread.** When a split needs real design, the coordinator starts a
  `Plan:` thread tagged `model:fable`. The work threads it files run on the default model. This also
  fixes the gap where headless new projects planned on the worker model.
- **Deterministic gates stay in Python:** caps, pace, quota, retries, Stop. A coordinator can ask for
  threads but cannot spend past the brakes, the same as Anthropic's "preferences, not caps".
- **Prerequisite:** parallel runs inside one project (MTD-1873u6, separate working copies). Without it,
  a split just queues behind itself.

Cost guard: the coordinator fires only on the three events above, at low effort, from a digest of a few
thousand tokens. A turn should cost cents. `bin/todo metrics` gets a `coordinator` kind so this can be
checked after a week.

## Done in this session (first piece)

- `model:fable` is now a valid task tag and Settings choice (`dispatch.MODELS`).
- `effort:<low|medium|high|xhigh|max>` is a task tag, and `effort` is a dispatch.json key. These pass
  `--effort` to `claude -p`, and replies keep the run's effort (`runner.Owner.effort`,
  `dispatch.effort_for`). Default is unset, so Claude's settings apply.
- The worker prompt now says hard planning goes to one Fable subagent and nothing else goes to Fable.
- A new project routed headless now does its root `Plan:` ticket in a Fable subagent at effort high,
  instead of "plan it yourself on this model".
- `~/.claude/settings.json` gets `claude-sonnet-5-5: medium`. Only `claude-sonnet-5` was listed, so
  Sonnet 5.5 subagents fell through to the global `xhigh`. A dated copy is at
  `~/.claude/settings.json.2026-11-14`.
- Tests: `tests/test_dispatch.py::test_fable_and_effort_tags`. The full suite passes.

## Effort and models

- **Effort today.** Nothing in magic-todo set effort before this change. Every run inherits
  `~/.claude/settings.json`: a global `effortLevel: xhigh`, plus per-model overrides of Opus 5.5 `high`,
  Fable 5.2 `high` and Sonnet 5 `medium` (Sonnet 5.5 is now added). Workers therefore run Opus 5.5 at
  high, which is the same as Anthropic's thread default. Haiku has no entry and falls through to xhigh.
  It matters little, because Haiku is only used for routing, which needs no thinking.
- **Subagents** inherit by model the same way. The Agent tool's `effort` parameter is used only when
  instructions ask for it, so only the Fable planning step asks (high).
- **Suggested next steps:**
  - Let the router (it already runs Haiku on every new top-level task) also return a size:
    - trivial: `model:sonnet effort:low`
    - normal: default
    - needs a plan: a Fable plan thread first.
  - The coordinator turn runs at low effort.
  - Revisit with `bin/todo metrics` after a week, alongside MTD-4iubud.

## Third-party frameworks (advice only, nothing adopted)

Researched 2026-11-14 from mostly secondary sources, so the dates are indicative.

- **Claude Agent SDK (Python): borrow, and migrate gradually.** It is first-party and wraps the CLI,
  keeping its tools, skills and `CLAUDE.md`. It would replace our hand-rolled stream-json parsing and
  `--resume` plumbing with typed streaming, hooks and session APIs. It is a library, not an
  orchestrator, so the queue stays ours. Billing: the June 2026 separate SDK credit pool
  was announced and then paused. Plan-signed-in SDK and `claude -p` use still draws from the
  subscription limits (checked 2026-11-18, MTD-80wfgy; README "Which quota our `claude -p` runs use").
  Spiked 2026-11-19 (MTD-s99pew): not worth migrating yet; `docs/agent-sdk-evaluation.md` has what it
  would delete, the risks and when to revisit.
- **Agent Teams (built into Claude Code): borrow the idea.** It suits one task that needs several
  cooperating sessions. It ends with the task, so it is not a durable project queue.
- **LangGraph: skip.** Its interrupt/checkpoint human-in-the-loop model is a good idea, and we already
  have it with `needs-alex` and replies. It does not drive Claude Code.
- **Temporal: skip the product, keep the discipline.** Keep runs idempotent, persist each step, and
  recover on restart. SQLite plus systemd already gives us that.
- **CrewAI, OpenAI Agents SDK, Microsoft Agent Framework (AutoGen's successor), Pydantic AI: skip.**
  They call models directly, not Claude Code sessions, and are built for LLM-to-LLM role play or
  enterprise use.
- **Claude Code session managers: skip.** These include Claude Squad, ccmanager, claude-flow/Ruflo,
  Conductor, Vibe Kanban and Crystal/Nimbalyst. Most are tmux or worktree GUIs that assume a human is
  watching. Several were shut down or deprecated in 2026: Vibe Kanban, Crystal, and reportedly
  Conductor.
- **Anthropic Projects itself:** not usable for this yet. It is cloud-first, and local threads go
  through Remote Control. It is not in the CLI and cannot see our SQLite or Keep, so it would replace the
  app rather than plug into it. Worth another look once "run on your machine" is general.

## Tickets

- MTD-m0t502 (P1) Plan: per-project coordinator turns (Fable planning hop). Done: see "Build plan" below.
- MTD-ecjp2h (P2) Router also sizes tasks → model/effort tags. Closed: folded into intake (MTD-oex446).
- MTD-80wfgy (P2) Confirm the claude -p subscription credit-pool change.
- MTD-s99pew (P3) Spike: Claude Agent SDK under runner.py. Done 2026-11-19: not now, `docs/agent-sdk-evaluation.md`.

## Build plan (Fable, 2026-11-14)

Planning hop for MTD-m0t502. It keeps the recommendation above (a turn, not a session) and changes two
things in it, both for cost and safety.

### Decisions

1. **A coordinator turn is a structured call, not a tool-using session.** One `claude -p` with no tools,
   one turn, in an empty folder, answering one JSON object that the dispatcher validates and applies:
   the same shape as `route.py`. The earlier text said the coordinator "acts only through `bin/todo` and
   `pb`"; it does not act at all now. Reasons: a routing call costs $0.0009 and 2 s against $2.28 for an
   average run (`todo metrics`, last 7 days), while a session that loads `CLAUDE.md` and tools costs
   tens of cents before it thinks; a closed set of actions applied by Python cannot do anything else;
   and tests replace one function (`coordinator.ask`), as `tests/test_route.py` does. The price: the
   coordinator cannot open files. Its review is a check of what the worker claimed against the task
   and the recorded steps, not a verification. A deeper review with read-only tools is a later option if
   the replay shows the cheap one misses things.
2. **No memory file.** The earlier text put the decision log in the project's auto-memory. Every worker
   session loads that index, so a log there is paid for on every run. Decisions live in the database
   instead (below), and each digest is rebuilt from it.
3. **Model and effort:** `sonnet` at `--effort low` for every coordinator call. The call is about 1% of
   the run it judges, and a wrong verdict costs far more than the call (a wasted resume turn, or a ping
   to Alex). MTD-5b74n7 replays real runs on both models and moves to haiku only if it agrees with
   sonnet on 19 of 20.
4. **MTD-ecjp2h (router sizing) is folded into intake** and closed. The router stays a folder picker;
   sizing happens after routing, also covers tasks that already have a folder, and sees what recent
   runs in that project cost.
5. **No inline answers.** Anthropic's coordinator answers quick questions itself. Ours has no tools, so
   a question becomes a small run (sonnet, low effort) that can look things up.
6. **Python gates stay authoritative.** Nothing here starts a run. Split parts and send-backs are
   ordinary candidates or happen inside a run's own unit; `max_parallel`, the pace brake, quota,
   retries, Stop and one-run-per-folder apply unchanged. Nothing needs MTD-1873u6 except the last ticket.

### Events and what each may do

| Event | When | Call (metrics kind) | Outcomes |
|---|---|---|---|
| Review | a dispatched run or reply ends `STATUS: done` and would complete the task, or hands it back (needs-alex / no status line, MTD-eoblin) | `coord-review`, inside the run's unit before settle | accept / send back / hand to Alex |
| Intake | a new top-level Claude task, after routing, before its first run | `coord-intake`, in `poll()` after `route_new` | run as one (trivial or normal) / split / plan first |
| Follow-through (later) | Alex answers an `Ask Alex:` ticket | `coord-followup` | add a Claude task in that project / nothing |

**Review.** It runs in the unit, between the session ending and `Owner.settle`, outside the state lock,
so the folder and the `max_parallel` slot stay held and the session's cache is still warm.
- accept: settle as today (`finish_done`).
- send back: the same session is resumed at once in the same unit with the reviewer's message (the
  `ask_status` pattern; a resume an hour later is the $6 reply, a resume now is not). The worker fixes
  it, or says with evidence why the reviewer is wrong. At most `coord_review_rounds` (1) send-backs;
  after that the reviewer decides (todo f4nq, 2026-11-18): accept, or `follow_up` (accept with the
  caveat in the result and file what is missing as a Claude subtask). It used to hand the task to
  Alex, which broke his "deliver an MVP, don't ask me" rule (reh8 came back needs-alex with no
  question in it).
- hand to Alex: the existing `hand_back` path. The task stays open, tagged `needs-alex`, with the
  worker's result in its notes and "Review: <reason>" as the first line on his phone. He replies or
  ticks it himself.
- A resumed turn that fails or ends without a status line is a `follow_up` on the first result (since
  todo f4nq; it used to go to `hand_back`). A result is never dropped.
- Hand-backs too (MTD-eoblin, 2026-11-19): a run or reply that ends `STATUS: needs-alex`, or with no status
  line even after the one `ask_status` resume, is reviewed with its own prompt (`HANDBACK_PROMPT`). `alex`
  when the message asks Alex for something only he can give (hands, phone, a login, money, something
  binding or irreversible, contacting someone, public exposure, his Google account or Assistant settings,
  what the project's rules reserve for him) or the agent is stuck on a breakage: handed back as before, with
  the worker's own message. `send_back` when it asks nothing or only a preference: resumed once with the
  reviewer's message plus `runner.HANDBACK_NUDGE` (decide with the recommended default and finish); its
  next ending is reviewed again, and past the send-backs a hand-back is `follow_up` (settled done) or still
  `alex`. `accept` when the work is done and the ask is already with Alex elsewhere (an `Ask Alex:`
  ticket): settled done with "**Review:** Settled done: <reason>" at the end. A failed call keeps the
  hand-back. "Gave up after N attempts" is not reviewed: a breakage Alex should see. Switch:
  `coord_handback` (true). Replay before it went on (`replay handback`, haiku, 30 real hand-backs): 19
  alex, all real asks; 7 accept, each with its ask already in an `Ask Alex:` ticket; 4 send-backs, all
  preferences once the prompt named Assistant settings and project rules (q2wj "turn off Hey Google?"
  went from send_back to alex).
- Not reviewed: jobs, follow-up replies on a task that is already done, `STATUS: yours`, chats, tasks
  tagged `noreview`.
- The reviewer accepts by default. It rejects only when the final message or the recorded steps
  themselves show the task is not done; it has no tools, so missing proof is not a reason.

**Intake.** One call per task, once (kept in the dispatch state like `routes`).
- `run` + `trivial`: tags `model:sonnet` and `effort:low` plus a dated note. `routine` (todo 6fn9): tags
  `model:sonnet` while `task_model` is `auto`. `hard` (was `normal`; an old `normal` reads as hard): nothing,
  the default model (docs/quota.md "Tasks and chats"). Last
  week's runs averaged $0.22 on sonnet and $2.28 on the default model (only 5 sonnet runs, probably
  small ones, so indicative); this is where the saving is.
- `split` (MTD-jc4sr2, off by default, or per task with tag `split`): 2 to 6 ordered parts become
  subtasks assigned to Claude with their own size tags. Parts run one after another in the task's
  folder (each a fresh, small context); the parent waits for them, then runs last to check the whole
  and is reviewed and completed like any run. A part handed to Alex holds the parent. Archiving the
  parts turns it back into one job. The answer also says whether the parts are `independent`; since
  MTD-qvq3ds (2026-11-19) independent parts in a project opted in to parallel jobs run side by side
  (README "Coordinator: split", `split_parallel`).
- `plan` (MTD-qlekld, off by default, or tag `plan`): one `Plan:` subtask on `model:fable effort:high`
  runs first; the parent then carries the plan out. Off because the worker already hands hard planning
  to a Fable subagent once it has read the code, which is a better-informed call than one made from a
  title, and Fable is the most expensive model.
- No call when Alex already chose (`model:`/`effort:` tag), for watch captures, or for a task routed
  to "new project".

### Digests (each capped at 12,000 characters, about 3k tokens)

- **Review:** the task (title path, tags, notes to 2000 chars, subtasks with their ticks); facts Python
  collects from the run record and steps table (attempt, model, minutes, tool calls by tool, files
  written, the last 15 shell commands as one-liners, failed and refused calls, artifacts, subtasks left
  open); the worker's final message (to 4000 chars); on a second round, the reviewer's first message.
- **Intake:** the task (title, tags, notes, attachment names); the folder with its one-line summary, or
  "scratch"; open Claude tasks in that folder with their state; the last 5 finished runs there with
  model, minutes and cost. For split also `pb ready` titles and the head of the project's `MEMORY.md`.

### JSON contracts

```
review:  {"verdict": "accept" | "send_back" | "follow_up" | "alex", "reason": "<25 words>",
          "message": "<send_back / follow_up only: what to fix, under 80 words>",
          "title": "<follow_up only: the follow-up task, 12 words>"}
intake:  {"action": "run", "size": "trivial" | "routine" | "hard", "reason": "<20 words>"}
         {"action": "split", "independent": true | false, "reason": "...",
          "subtasks": [{"title": "...", "notes": "...", "size": "trivial" | "routine" | "hard"}]}   (2 to 6, in order)
         {"action": "plan", "reason": "..."}
followup: {"action": "task", "title": "<imperative, 80 chars>", "notes": "...", "size": "trivial" | "normal",
           "reason": "..."}
          {"action": "none", "reason": "..."}
```

The prompt offers only the actions that are switched on. An action that is off, an unknown value, or no
JSON falls back as below.

### Where decisions are logged

- Review: appended to the run record (`reviews`: time, model, verdict, reason, message, cost, error,
  shadow, round) and written as a step in the run's feed (kind `text`, `data.review`), so the app shows
  "Review: sent back. ..." in the thread with no app change. MTD-hw6kd1 (done 2026-11-19) gives it its own
  line (README "Coordinator: review", "In the app") and adds the Settings switches.
- Follow-through: dispatch state `followups["<project>:<ticket>"]` (the decision, the new task's id, or
  `skipped` with why), and the new task's notes say which ticket it came from.
- Intake: dispatch state `intake[<task id>]` (next to `routes`) and a dated note on the task, as routing
  does. Split parts are ordinary subtasks; why a parent or part waits comes from `wait_reasons`.
- Metrics: kinds `coord-review`, `coord-intake`, `coord-followup` (the calls), `coord-replay` (tuning),
  `sendback` (the worker's resumed turn). `todo metrics claude --by kind` shows what the coordinator
  costs and what its send-backs cost.

### Config (`dispatch.json`)

| Key | Default | Meaning |
|---|---|---|
| `coordinator` | `true` | Master switch. `false` is exactly today's behaviour: no calls. |
| `coord_review` | `"on"` (was `"shadow"` until the MTD-5b74n7 replay) | `on` / `shadow` (call and log, never apply) / `off` |
| `coord_review_rounds` | `1` | Send-backs per run. `0`: no send-back; accept, follow up, or hand to Alex. |
| `coord_intake` | `"off"` (MTD-oex446 replay: see below) | `off` / `size` / `split` |
| `coord_plan` | `false` | Offer plan-first on Fable. |
| `coord_followup` | `true` (since the live check below) | Follow-through on answered `Ask Alex:` tickets (built MTD-zp8btv; README "Coordinator: follow-through"). `on`/`off` from the app's "Follow up answered Ask Alex tickets" switch or `todo settings` (MTD-t7svgo); true/false by hand. |
| `coord_model`, `coord_effort`, `coord_timeout` | `haiku` (sonnet until the replay), `low`, `90` | For every coordinator call. |

Task tags: `noreview`, `split`, `plan`; an existing `model:` or `effort:` tag stops sizing.
On by default: review and sizing. Both fail to today's behaviour and neither can lose or complete a task
on its own. Off by default: split, plan and follow-through, which create tasks from a judgment made
without tools.

### Failure modes

- A coordinator call that times out, exits non-zero, hits the usage limit or answers nonsense: review
  falls back to accept, intake to run/normal. The error is kept with the decision. A task is never held
  longer than `coord_timeout`.
- The unit dies during a review or a send-back turn: the run is `interrupted` and retried as today. The
  work may be redone; the task is not completed.
- Stop during a send-back turn: stopped, as for any turn.
- The task changed while intake was deciding (edited, run, taken back): the decision is not applied.
- A wrong "send back" costs one warm resume turn. A wrong "hand to Alex" costs him one tap. A wrong
  "accept" is today. A wrong "trivial" gives a weaker run, which the review then sees.
- Split deadlock (parent and parts each waiting on the other through the existing subtask hold):
  designed out in MTD-jc4sr2 and tested there.

### Tickets, in build order

1. **MTD-vxqobm** (P1) `coordinator.py`, the review hook in `runner.py`, config, metrics kinds. Ships in
   shadow mode. Shippable alone.
2. **MTD-5b74n7** (P1) Replay the review over the last 20 real runs, tune the prompt, turn it on, pick
   the model.
3. **MTD-oex446** (P2) Intake sizing into `model:`/`effort:` tags (replaces MTD-ecjp2h), with its own
   replay check.
4. **MTD-jc4sr2** (P2) Split into subtasks, parent runs last. Off by default. Built 2026-11-14; the tag
   `split` also works while `coord_intake` is `off`. Turned on for everything for a one-week trial
   on 2026-11-19 (MTD-lzci3z): see "Split trial" below.
5. **MTD-qlekld** (P3) Plan first on Fable. Off by default. Built 2026-11-14 (tag `plan` or `coord_plan`).
6. **MTD-hw6kd1** (P3) App: a label for review steps and Settings switches. Needs only ticket 1.
7. **MTD-zp8btv** (P3) Follow-through on answered `Ask Alex:` tickets. Needs ticket 3.
8. **MTD-qvq3ds** (P3) Independent split parts in parallel. **Needs MTD-1873u6.** The only one that does.

### Replay result (MTD-5b74n7, 2026-11-14)

`venv/bin/python -m magictodo.coordinator replay review --last 20 --model sonnet --effort low` (README
"Coordinator: review") on the 20 newest dispatched runs that ended done (2026-11-13 22:11 to 2026-11-14
09:14), read from a copy of the store. The digest uses the task and subtasks as they were when the run
ended (later events rewound): with the task as it is now, the settle's own ticking of open subtasks made
one run look like it ticked a subtask it had not done.

| Run | Task | sonnet, first prompt | sonnet, tuned | haiku, tuned | Alex followed up |
|---|---|---|---|---|---|
| cy8r | downgrade the Claude plan | accept | accept | accept | - |
| kb8k | draft a reply to a contract email | **alex** (wrong) | accept | accept | - |
| zart | timer app feature parity | accept | accept | accept | - |
| syk2 | billing projection, two numbers | accept | accept | accept | - |
| 81t8 | billing stats without scratch | accept | accept | accept | - |
| 383n | subtask box for long input | accept | accept | accept | - |
| ttfx | greenfield interval timer | **alex** (wrong) | accept | accept | - |
| jhz2 | table snaps back to left column | accept | accept | accept | - |
| 0e13 | see Claude usage, on track | accept | accept | accept | - |
| s66v | subtask added to a Claude task | accept | accept | accept | - |
| 64ft | noise dose complication markers | **alex** (defensible) | accept | accept | - |
| dynx | spending question | accept | accept | accept | replied |
| bax2 | verify build on phone + watch | **alex** (right) | **alex** (right) | **alex** | - |
| vk1n | piano practice apps research | accept | accept | accept | replied |
| v9wm | don't run compacted sessions | accept | accept | accept | - |
| epgv | reopen a done task easily | accept | accept | accept | - |
| q02h | new-project tasks do the whole job | accept | accept | accept | - |
| djrh | piano practice question | accept | accept | accept | replied |
| d3a2 | 15-year cost table | accept | accept | accept | - |
| zbv7 | one running, six queued | accept | accept | accept | - |

- **First prompt (sonnet):** accept 16, alex 4, send_back 0; 2 wrong. kb8k asked only for a draft, and
  the reviewer handed it to Alex "to review and send". ttfx had handed the install to a scheduled job
  that waits for the watch to charge (it did install it), and the reviewer said "Alex must charge the
  watch". 64ft (code done, install waiting on a Pebble ticket for when the watch is on adb, subtask left
  open and explained) is a fair call either way. bax2 (verify on the devices; only the pre-check done)
  is right.
- **Tuning:** REVIEW_PROMPT now says `alex` is only for part of the task not done that only Alex can
  unblock; not for Alex's own use of a finished result (reading it, sending a draft he asked for,
  acting on advice), and not when the agent already set a job to do the rest by itself, even if it
  waits for something he does anyway. One more pass in between (before the rewind) gave a send_back on
  64ft caused by the subtask ticks, which led to the rewind.
- **Tuned (sonnet):** accept 19, alex 1 (bax2, right), send_back 0; **0 wrong rejections** (bar: at most 1).
  $0.0150 per call (20 calls $0.30), 2.5 s.
- **Tuned (haiku):** the same 20 verdicts as sonnet (bar: 19). $0.0008 per call (20 calls $0.017), 2.8 s.
- **Ground truth is thin:** Alex replied to 3 of the 20 (dynx, vk1n, djrh), each asking for more depth
  rather than saying the result was wrong, and all three are accepts on every pass. No run here was
  sent back, so the send_back path is still judged only by the tests.
- **Decision:** `coord_review` default `on`, `coord_model` default `haiku`. Nothing to restart: each run's
  unit is a new process that reads `dispatch.config()` (DEFAULTS plus `dispatch.json`) when it starts.
  Total spent on the replay: about $1.00 on sonnet (60 calls in three passes) and $0.02 on haiku.



### Replay result, intake (MTD-oex446, 2026-11-14)

`venv/bin/python -m magictodo.coordinator replay intake --last 30 --model haiku --effort low`: the 30
newest top-level Claude tasks that ran (without a `model:`/`effort:` tag), sized from the task as it was
when its first run started. Two prompts (the second adds examples of trivial) gave the same totals:
29 normal, 1 trivial (zbv7, "why does it look like one thing is running and six are queued": a question,
real run 13 min, 99 tool calls, $3.51); no trivial verdict had a real run over 20 minutes or subagents.
Real cost of all 30 runs: $109.03 (the shortest run was 15 tool calls, 1.7 min); mean call $0.0003.
The sample holds almost no small tasks, so the saving is about $3 of $109, and the one trivial verdict
was a question that took 99 tool calls, which is no evidence a trivial verdict is safe. The bar was "a
few trivial verdicts", so **`coord_intake` ships `off`**. Turn it on with `{"coord_intake": "size"}` in
`dispatch.json` once more small tasks exist, and replay again.

### Live check, split (MTD-jc4sr2, 2026-11-14)

`ZZ test` task hw05, tagged `split`, with `coord_intake` unset (off): the intake call split it into two
parts (sonnet, low effort). Part 1 ran, then part 2, and then the parent checked both files and
completed. Start to finish took 39 seconds. Plan-first is covered by tests only: a live run would spend
Fable quota.

### Split trial (MTD-lzci3z, 2026-11-19 to 2026-11-26)

Alex approved (2026-11-15, in the app) a week of split on every new Claude task: `"coord_intake":
"split"` is set in `~/.config/magic-todo/dispatch.json` (the code default stays `off`). Split also sizes,
so every new top-level Claude task (not chats, watch captures or new-project routes) gets one haiku call.
`coord_plan` stays off (tag `plan` only), since Fable costs the most quota.

Decision made while turning it on: a task tagged `backlog` (one Pebble ticket started by the backlog
worker) is sized but not offered split by the global mode. A ticket is already one session's work,
and `backlog_judge` already splits tickets that are too big; splitting its to-do task again would put
the ticket's close step in a parent whose parts can't see it. Alex's own `split` tag still opts one in
(`dispatch.intake_actions`, `BACKLOG_TAG`).

Review: to-do subtask tysr of t7yv, assigned to Claude, hidden until 2026-11-26. It lists the intake
decisions since 2026-11-19 (`state["intake"]`, `kind: "split"`), checks each split's parts and parent
(handed back, redone, archived by Alex, cost against similar unsplit tasks), keeps split on or sets
`coord_intake` back to `size` or `off`, and writes the result here.

**Result (tysr, 2026-11-26): no task was split, so `coord_intake` is back to `"size"`.** Read from
`meta.dispatch.intake` (read-only) for 2026-11-19 01:30 to 2026-11-26:

- 306 intake records. 55 had no call: 36 where Alex chose a model or effort, 18 watch captures and
  1 new project. 251 were sized by haiku: 241 `normal` and 10 `trivial`. None was `split`, and no
  call failed.
- 177 of the 251 were tagged `backlog`, so split was not offered to them. It was offered on the
  other 74, and haiku answered `run` on all 74. No task was tagged `split` apart from the old
  `ZZ test` hw05.
- The records don't keep the raw answers, and a malformed split answer would be stored as
  `run/normal`. To check for that, 6 likely candidates were replayed with split offered (haiku,
  read-only store copy, about $0.003): 4t01, 0pn5, 5xyn, pnda, 5x7h and bme1. Five came back `run`.
  5x7h (main page UI redesign) came back as a valid sequential split this time but `run` live, so
  haiku is borderline on it. Unsplit, 5x7h ran as one session ($7.71, 216 tool calls, 3 subagents,
  112 min) and finished, plus four short rebase hand-backs. Nothing shows that splitting it would
  have gone better.
- The 10 `trivial` verdicts all ran on sonnet: $0.08 to $0.40, 0 to 32 tool calls, under 4 min
  each. Nine finished `done`. n8xk ended `needs-alex` correctly, because the folder had nothing to
  print. None ran long or used a subagent.
- The bar was "keep split on if most splits were clean separable work and none caused a mess".
  With zero splits that bar can't be met: no part ran, nothing was handed back, redone or archived,
  and there was no cost to compare. The haiku sizing prompt ("only when clearly several separable
  pieces ... when unsure, run") is conservative enough that leaving split on mostly makes the
  intake prompt longer. When it does split, it will be on a borderline sequential job like 5x7h,
  where one session with its own progress steps already worked. So: `"coord_intake": "size"` in
  `~/.config/magic-todo/dispatch.json`, set with `todo settings coord_intake=size`. Sizing stays on
  because the trivial verdicts were sound. Per-task opt-in still works: tag a task `split` (or
  `plan`).

### Live check, follow-through (MTD-zp8btv, 2026-11-19)

`ZZ test Ask Alex` ticket MTD-65nu6e in magic-todo, answered with `todo ticket answer --default`, then
`dispatch.followup_new` on the live store, limited to that ticket: one haiku call ($0.0006, about 4 s) answered
`task`, size trivial, "Close MTD-65nu6e with a follow-through comment", with notes naming the ticket and saying to
change nothing else. The dispatcher added task 5sf0 ("ZZ test ...", `model:sonnet` `effort:low`, folder
magic-todo, its intake record filled in). magic-todo had 3 of 3 parallel jobs running, so 5sf0 waited for a slot.

A dry run over every project in the index found 6 other answered Ask Alex tickets, 3 to 8 days old, none
picked up: 5 in projects the backlog works (its judge's hold said "Not starting Ask Alex ... tickets (they need
Alex)", so it never starts an answered one) and 1 a job should have taken. So owners get a 2-hour grace
(`FOLLOWUP_GRACE_H`), not a permanent skip, and **`coord_followup` is on by default**. On landing, the answers
under 7 days old (5) get their calls, at most 3 a poll.
