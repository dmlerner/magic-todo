# Quota: one owner for what magic-todo spends

todo cpbz, 2026-11-18. Alex (chat wq17): no hard limits beyond a safety floor; "smart system, not
hard rules"; stalls are worse than spending. Before this, limits were spread over pace.py (a weekly
pace brake), backlog.py (per-day and parallel caps), dispatch.py and jobrun.py, each with its own
idea of "too much".

Code: `magictodo/quota.py` (all policy), `magictodo/usage.py` (plan and weekly usage),
`magictodo/metrics.py` (`call_costs`, `est_cost`), `magictodo/runner.py` (`live_usd`),
`magictodo/backlog_judge.py` (the backlog's judgment, `docs/backlog.md`). Tests:
`tests/test_quota.py`. Backtest of the runaway rule: `docs/quota-backtest.md`,
`tools/quota_backtest.py`.

## Who asks

Everything magic-todo starts goes through `quota.gate()` before it launches: dispatched Claude
tasks (`dispatch.py`), backlog tickets (they are ordinary tasks), managed jobs (`jobrun.gate`),
chats, routing and planning hops. The dispatcher's poll calls `quota.sweep()` every couple of
minutes for the sessions already running. No limit logic lives anywhere else.

## The hard rules (the only caps)

1. **Out of usage.** A run hit the plan's limit (`runner.quota_block`): nothing starts until that
   reset. It would only fail.
2. **The 10% reserve.** Managed work never uses the last 10% of the weekly plan; that is for
   Alex's own sessions. At 90% used, nothing new starts until the weekly reset. Running sessions
   are not killed; they finish their current step. A stale usage reading still counts (within a
   week used % only grows, so an old reading is a floor).
3. **Runaway pause.** One task or one job quietly eating a lot (rule chosen by backtest, below). A
   trip pauses only that task or job and asks Alex once on his phone: approve or stop. This is the
   one legitimate Ask Alex in the quota system.

**Exempt** from 2 and 3 (only rule 1 holds them): what Alex asked for directly. That means a reply
to a run, a chat turn, a task tagged `now`, and `todo job run --now`.

Nothing else is a cap. The backlog's `backlog_per_day` / `backlog_parallel` are hints the backlog's
judge weighs (`docs/backlog.md`). The old pace brake (`pace.py`) is display-only (todo 9f01, Alex
2026-11-18: no pausing or slowing beyond the rules above): the usage meter's On pace / Close / Over
pace and the pace line in the app, `todo usage` and `todo quota` are for his information; the judge
does not see pace and the fallback does not scale by it. `max_parallel` (sessions at once,
for the machine's sake) and a job's own `max_per_day` (its loop guard) are not quota policy and
stay where they are.

## The runaway rule

From the backtest (`docs/quota-backtest.md`, 8.8 days of managed history plus a month of older
transcripts):

| unit | pause when | about |
|---|---|---|
| task root (one request: the root task with all subtasks, retries, replies, sendbacks, chat turns) | $90 in total | 5% of a Max 20x week |
| task root | $55 in any trailing 3 hours | 3% |
| job (by name) | $36 in the trailing 24 hours | 2% |

Zero trips on the managed history (well under once a month); the biggest managed task is 2.8x
below its cap. It would have caught the $120-285 photo and listing crawls and the $285 ticket
loop of October. It leans towards spending: a $71 unattended loop would have passed.

**A trip:** a running session of that task is stopped (its session kept, so a reply continues
it), the task and its open subtasks are taken back from Claude (chats keep theirs; the gate holds
them), a job is paused (`by: quota`), and Alex gets ONE notification that opens the app's Claude
screen. Until he answers, the gate holds every launch for that task or job. He answers:

- **Approve** (app: "Approve more"; `todo quota approve KEY`; `POST /api/quota/answer`
  `{key, verdict: "approve"}`): the cap goes one step ($90, job $36) above what it has spent, and
  the 3-hour burn check is quiet for 3 hours. The tasks go back to Claude; a job quota paused is
  resumed. It asks again only at the next step.
- **Stop** (app: "Stop it"; `todo quota stop KEY`): the task stays taken back from Claude and the
  job stays paused. Handing the task to Claude again starts over (it re-asks at the next trip).

KEY is `task:<id>` or `job:<name>`, as `todo quota` shows it.

## How spend is measured

- **API-equivalent $** from `metrics.db` (`claude_calls.cost_usd`), via `metrics.call_costs`.
  A resumed session (reply, sendback, chat turn) reports its running total, not the call's own
  cost, so `metrics.record_call` stores the reported figure in `session_cost_usd` and the call's
  increase over the session's previous row in `cost_usd` and `model_usage` (MTD-k75sc1, 2026-11-18).
  With no earlier row (or a total that went down) it estimates from the process's own tokens at
  list prices and marks the row `extra.cost_estimated`. Rows from before were repaired once, when
  the column was added (`metrics.repair_costs`); that took the 7-day "Replies" from about $550 to
  $182 and all recorded spend from $1,421 to $978. The runner's run totals (`api_equiv_usd`, a
  task's cost in the app) use the same own share (`runner.run_usd`). Runs written before that were
  repaired once with `todo metrics repair-runs` (MTD-ngj6kn, 2026-11-19; idempotent, safe to rerun):
  each run with calls in metrics.db gets the sum of its runner calls' `cost_usd` (`metrics.RUN_KINDS`:
  run, reply, status, sendback and the job- ones; coordinator calls were never part of a run's total);
  runs with no rows there keep their figure. 122 runs changed, $833 to $363; all runs $1,595 to $1,125.
- **Live estimate.** A running session writes `live_usd` into its run record every 90 seconds,
  from each message's token usage at list prices (`metrics.est_cost`). The sweep counts it, so a
  fast crawl is paused mid-run instead of after its call ends. The cap can still overshoot by up
  to about 90 seconds of spend.

## $ to % of the week

The rules are in $ so the conversion can be retuned without touching them. % is for display only:
`quota.pct_per_usd()` = 0.055 %/$ × 20 / plan multiplier. 0.055 was measured on the whole account
against the plan's own used % while it was Max 20x. A Max 5x week has a quarter of the room, so
each $ is 4x the %. Check (2026-11-18): this week's corrected app spend is $116 → 6.4%, against
6.3% total used.

The usage monitor's own %-per-token ratio is no longer used for this: it weighs cache reads like
output and put $90 at 0.7%, when $ against used % says ~5%. The app share in `todo usage` and the
app's usage card now use the same $-based conversion.

## The plan tier

No hand-set override. `usage.plan()` reads the account's OAuth profile
(`GET https://api.anthropic.com/api/oauth/profile`, Claude Code's own access token), cached in
`~/.local/share/magic-todo/plan.json` and re-checked at most hourly on a usage poll. If the live
call fails, the last live reading is used (flagged stale after 26 hours), else the tier in
`~/.claude/.credentials.json`, which is always flagged stale ("from the last login, may be out of
date" in the app): it is the tier of the last login, not of now.

On 2026-11-18 the live profile says **Max 20x** (`default_claude_max_20x`, $200/month): Alex's
move to Max 5x has not taken effect yet. When it does, the app shows Max 5x within the hour and
the $→% conversion follows (each $ counts 4x more of the week). The $ thresholds do not change;
re-run the backtest if they start tripping often.

## Where to see it

- `todo quota`: the plan (and where it came from), the week, the reserve and any hold, the runaway
  rule in $ and %, trips waiting for an answer, and the biggest tasks and jobs this week against
  the rule. `todo quota approve|stop KEY` answers a trip. `--json` for the raw status.
- `GET /api/quota`, `POST /api/quota/answer`. `GET /api/settings` carries the same as `quota`.
- The app: Claude screen, usage card. A pending trip (with Approve more / Stop it) or a hold opens
  the card by itself. Settings → Quota shows the hold or the rules in one line.
- The backlog's judge gets `quota.brief()` (reserve, used %, headroom, pending trips) in its facts.

State: `~/.local/share/magic-todo/quota.json` (trips and answers).

## Context size: compact_window stays at 200k (todo xqpg, 2026-11-27)

Question: job runs are most of the spend ($836 of $968 API-equivalent in the week to 11-27) and most
of that is cache read/write, so would compacting unattended sessions earlier (`compact_window`
120k or 100k instead of 200k, README "Short sessions") pay? Measured with `tools/context_cost.py`
over every main-thread turn of runs, replies, send-backs and job runs (7 days: 527 sessions,
19.9k turns; 14 days gives the same shares).

| context at the turn | turns | share of cost | $/turn |
|---|---|---|---|
| under 60k | 6,028 | 27% | 0.042 |
| 60k to 100k | 8,013 | 37% | 0.044 |
| 100k to 140k | 4,432 | 26% | 0.055 |
| 140k and over | 1,400 | 10% | 0.066 |

Only 10% of the cost is at 140k+, and a turn there costs only 1.5x a small-context turn: output and
cache writes don't grow with context, only the 0.1x cache read does.

Two facts make an earlier window lose:
- Claude compacts at the window minus about 33k (every compaction this fortnight fired at 166k to
  170k with the window at 200k). So 120k means compacting at about 87k, and 100k at about 67k.
- After a compaction the next turn's context is about 48k (median of 102; p25 45k, p75 53k), not
  the 15k to 20k in the compaction's own `postTokens`: the 14k system prefix plus the summary,
  the kept messages and re-attached files. So a compaction at 87k only removes about 40k.

Simulation (same turns, context dropped to 48k at each new trigger, each compaction costing a read of
the context, a ~10k summary, re-writing ~35k of cache and 3 re-orientation turns):

| compact_window | compactions added | main-thread cost change |
|---|---|---|
| 200k (now) | 0 | 0 |
| 160k | 112 | +0.1% |
| 140k | 212 | +2.7% |
| 120k | 417 | +9.6% |
| 100k | 1,154 | +45% |

The cache read saved at 120k is about $128 a week, and the 417 extra compactions cost about $218.
Even with a 5k summary and no re-orientation, 120k still loses and 140k saves about 1.6%, too
little for the lost detail. Handing off to a fresh session doesn't change this: a fresh session
starts at about 43k too.

Compaction does not hurt outcomes here: over 14 days, 70 of 72 compacted runs ended `done` (2
`needs-alex`, none failed) with 1 retry (1.4%), against 14 retries in 1,077 uncompacted runs (1.3%).

Also checked: the 1-hour prompt cache. 28% of Opus main-thread cost is 1h cache writes (2x input
price, against 1.25x for the 5-minute cache), but 2.1% of turns come more than 5 minutes after the
previous one (long tools, subagents, waits), and with a 5-minute cache those re-write the whole
context: +2.4% overall. The 1h cache is the cheaper one.

The levers left are the number of turns and the ~48k floor (system prompt, CLAUDE.md files, the
dispatch prompt), not the window. Re-run `tools/context_cost.py` if Claude's compaction or the
post-compaction size changes.

## Backlog on Sonnet (todo zcm5, decided 2026-11-27)

**Why.** Over the 7 days to 2026-11-27, Opus was $932 of $968 API-equivalent (96%,
`todo metrics claude --by model`): 479 `run` sessions averaging $1.74. The overhead kinds
(backlog-judge, state, triage, route, coord-*) were about $13, already tight. The week was at 44%
after 2.8 days (about 15.7% a day), so the 90% reserve would have held everything from about Monday
evening until the Wednesday 01:00 reset. Most of those sessions are backlog tickets: 141 ticket runs
in the 7 days before, $301, all on Opus.

**What.** One setting, `backlog_model` (`todo settings backlog_model=sonnet|opus|haiku|default`,
default `sonnet`). Every session the backlog starts for a Pebble ticket gets a `model:<it>` tag
(`backlog.session_model`, `model_tags`), so the dispatcher runs it on that model. `default` means
no tag: claude's default, Opus, the old behaviour. Untouched: tasks Alex assigns himself, chats (both
picked per task since todo 6fn9, next section), managed jobs, follow-ups, re-checks (on the default), and the blocked-ticket reviews (already
`model:sonnet`). Alex can still swap one task's model in the app.

**Escalation to Opus**, never the other way:
- the judge (`backlog_judge.py`) may add `"model": "opus"` to a start or split for a ticket that
  looks hard: design across many files, a subtle bug or race, a live-data migration, a ticket an
  earlier session found hard. It sees the setting as `hints.session_model`; not for priority alone.
- a retry after any failed run of the ticket (a failure records the `model` it ran on) goes to Opus
  by itself, judge or fallback.
- a Sonnet session's notes (`CHEAP_NOTE`) tell it: if the ticket needs deeper reasoning, leave it
  in_progress with a comment saying what is hard and end STATUS: done; the next run is on Opus.
The log and the ticket's start comment name the model ("started on sonnet").

**Flip back:** `todo settings backlog_model=default` (or `opus`). Takes effect on the next tick.

### Measuring it (the week of 2026-11-28 to 2026-12-04)

`todo backlog compare` (`magictodo/backlog_stats.py`) puts the backlog's ticket runs of the 7 days
before 2026-11-28 beside the 7 days from it (`--split DATE`, `--days N`, `--json`), overall and per
model: runs, tickets, runs that closed their ticket (closed between the run's start and 30 minutes
after its end) and the close rate, retries (runs of a ticket that had an earlier run) and the retry
rate, $ (every Claude call of the task, from metrics.db), $ per run and $ per closed ticket.
Reviews are left out. About 10 s (one `pb list` per project).

Baseline it printed on 2026-11-27 (before: 2026-11-20 to 11-26, all Opus): 141 runs, 140 tickets,
137 closed (97%), 3 retries (2%), $301.21, $2.14 a run, **$2.20 per closed ticket**.

Also worth a look the same day:
- `todo metrics claude --by model --days 7`: Opus's share of the week (96% before).
- `todo metrics claude --by kind --days 7`: `run` $ and count against about 480 runs / $836 before.
- `todo usage`: the weekly % a day (15.7% before), and whether the 90% reserve held anything.
- Quality the numbers miss: skim a few Sonnet-closed tickets' close comments, and the Opus
  escalations in `todo backlog` (the log) to see whether the judge escalates sensibly.

Keep Sonnet if the close rate stays within about 5 points of 97% and the retry rate under about 8%
while $ per closed ticket falls; flip back (or raise more tickets to Opus) if it doesn't. A Claude
re-check task (a subtask of todo zcm5, hidden until Sat 2026-12-05) runs this and writes the
result here.

## Tasks and chats: Sonnet or Opus per task (todo 6fn9, decided 2026-11-27)

**Why.** With the backlog on Sonnet, what is left on Opus is everything else the dispatcher runs.
The 7 days to 2026-11-27 (`todo metrics claude --by pick --days 7`): Opus `run` 417 sessions $832,
Opus `reply` (chat turns and follow-up replies) 352 calls $108, against Sonnet `run` 69 sessions $12.
Most tasks Alex assigns are lookups, small edits and ops that Sonnet does as well.

**What** (`magictodo/taskmodel.py`, the one place the policy lives):
- **Tasks Alex assigns.** The intake call (`coordinator.intake`, haiku, once per new top-level task,
  `coord_intake=size`) now sizes `trivial | routine | hard`. trivial: `model:sonnet` + `effort:low`
  (as before). routine (lookups, small or mechanical edits, research summaries, ops, status checks):
  `model:sonnet`. hard (design, debugging, multi-file changes, anything involving money, legal or
  health, anything ambiguous, and every failed or unsure call): no tag, the default (Opus). The
  reason is in the task's notes, on the run (`model_pick` = model, by, why) and on the run's first
  step ("Started on sonnet (picked at intake: ...)"), which the app shows in the task's activity.
- **Chats** run on Sonnet. The chat session is told to tag its own chat `model:opus` when Alex asks
  for Opus (or a deeper model) or the talk turns into real thinking; the next reply turn reads the
  tag. Alex can do the same with the app's model picker. Work a chat files as a job is sized like
  any task.
- **Escalation to Opus**, never the other way, and only for a model this policy picked (intake,
  backlog or chat; never Alex's own `model:` tag):
  - a retry after a failed run, an interrupted one (not a reboot, a launch fault or a read-only
    run asking for the folder) or a hand-back runs on Opus, and the rest of that cycle stays there;
  - a Sonnet session the intake put there is told it may end `STATUS: needs-opus <what is hard>`;
    the same session then resumes on Opus at once, using no attempt (like `needs-write`). From an
    Opus run or one on Alex's tag it is a plain hand-back.
- **Override:** the app's model picker (it sets a `model:` tag; its "Default" line says "Picked per
  task" while this is on), or `todo edit ID --tag model:opus`. A `model:`/`effort:` tag set before
  intake also skips the sizing.
- **Flip back:** `todo settings task_model=default` (Settings, "Sonnet or Opus per task"). routine
  then gets no tag (only trivial is cheap, as before), chats run on the default, and nothing
  escalates. `coord_intake=off` also stops the per-task pick (tasks run on the default) but chats
  stay on Sonnet.
- Not covered, still on the default: re-check subtasks and other Claude subtasks below the top
  level, follow-ups, watch captures and new-project routes (intake skips them).

**Measuring.** metrics.db `claude_calls.extra` has `model_by` (intake, chat, escalated, backlog, tag,
default) and `model_why` on every run and reply. `todo metrics claude --by pick --days 7` groups by
kind, model and `model_by`; `--by model` gives Opus's share. Escalations show as `model_by =
escalated`. The zcm5 re-check (2026-12-05) also looks at these: Opus's share of `run`/`reply`, how
often an intake pick escalated, and a skim of Sonnet-finished Alex tasks that he reopened or
replied to. Keep Sonnet if fewer than about 1 in 10 Sonnet picks escalate or get reopened.

## Later

Re-run `tools/quota_backtest.py` after about a month of history, especially for backlog tickets
and chat turns, which barely appear in the data so far.

## Monthly API credits (MTD-u099yj, decided 2026-11-19)

**Decision: use them.** Unattended runs (backlog tickets, managed jobs, routing/planning hops) should
spend the plan's monthly API credits first and fall back to the weekly plan when they are gone.
Waiting on Alex to claim them (MTD-xnfdu7, `Ask Alex:`); the code is MTD-y2drxl, blocked on it.

Facts (official: platform.claude.com/docs/en/about-claude/api-credits-for-subscribers, and Help
Center 15036540, both read 2026-11-19):

- **Amount.** $100 a month on Max (5x), $200 on Ultra (what the profile reports as Max 20x).
  Credits arrive each billing cycle after the plan payment, expire at its end, no rollover.
- **What they cover.** The Claude API, Agent SDK, Managed Agents and playground, and `claude -p`
  when it runs with an API key from the linked Console org (Help Center 15036540). Not interactive
  Claude Code, not the Claude apps. Signed-in runs keep drawing on the weekly plan (README "Which
  quota our `claude -p` runs use").
- **When they run out: no money.** No payment method is needed. With no purchased credits, requests
  fail with "Your credit balance is too low to access the Anthropic API ..." until the next cycle;
  usage is never charged to the Claude plan. Money is spent only if someone buys credits or turns on
  auto-reload in the Console, so the rule is: never add a card or auto-reload to that org.
- **Claiming.** claude.ai Settings > Billing > API credits: link a Console org (create one in the
  flow) and accept the program terms. One plan links to one org and only support can change it.
  Then create an API key in that org. This is Alex's account and a legal-terms click, so it is his.

Why it is worth it now (the ticket said "low value until the weekly limit binds"; it binds):

- On 2026-11-19, 1.6 days into the week, the plan was at 32% used, on track to reach the 90%
  reserve around day 4-5 and pause managed work.
- $ of API credit is exactly the API-equivalent $ quota.py already measures. On Ultra, $200 a month
  is ~11% of one week (0.055 %/$). After the move to Max 5x it is $100 at ~0.22 %/$, ~22% of one
  week: about a fifth of a week's room each month, for free, which otherwise expires unused.

How it will work (the build ticket):

- Key in `~/.config/magic-todo/anthropic_api_key` (chmod 600). If present and the credits are not
  marked spent, `runner.py` (the one place that builds the run env; today it strips
  `ANTHROPIC_API_KEY` to stay on the plan) sets `ANTHROPIC_API_KEY` for unattended runs only. Runs
  Alex asked for directly (replies, chats, `now` tasks) stay on the plan so they never fail.
- A run that fails with "credit balance is too low" marks the credits spent until the next cycle
  and is retried on the plan at once, so nothing stalls.
- `metrics` tags each run's pool (`apiKeySource` in the stream's init event: `ANTHROPIC_API_KEY` vs
  `none`); `todo quota` shows credit $ used this cycle and whether they are spent; the weekly
  reserve and the $→% display count only plan-pool spend.
