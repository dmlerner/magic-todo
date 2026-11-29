# The self-running Pebble backlog

todo r2rq, 2026-11-18. Alex (chat wq17): "something should absolutely pick up unblocked pebble
tickets (and check on blocked ones even if it's me it's blocked on, maybe some other thing will make
it obsolete). self-perpetuating/healing backlog." Before this, nothing started a ticket unless a
person ran the ticket-loop skill or a job worked its own project: the 20 UI tickets of MTD-08toew sat
untouched overnight.

todo cpbz, same day. Alex: "we shouldn't have hard limits, it should like ask a claude to think
about if proceeding makes sense. smart system, not hard rules." So what to start, retry or drop is
now a cheap Claude judgment each tick (the judge, below); the old numbers are hints. Quota policy
for all of magic-todo is in `magictodo/quota.py` (`docs/quota.md`).

Code: `magictodo/backlog.py` (the worker), `magictodo/backlog_judge.py` (the judge's facts, prompt,
parsing and fallback), `magictodo/cli_backlog.py` (`todo backlog`), timer
`systemd/todo-backlog.{service,timer}` (every 10 minutes), tests `tests/test_backlog.py` (with a
stubbed judge).

## How it works

Each tick (`todo backlog tick`):

1. **Reconcile** the tickets it started (its *claims*) with their to-do tasks. Closed ticket: done.
   Run still queued or running: wait. Run ended and the session left the ticket open or blocked:
   the session's choice, done. Run ended with the ticket still `in_progress`: a *failure*,
   recorded with what the run said; a done run puts the ticket back to open for another go, a
   handed-back one sets it blocked with the run's first line as a comment (the review below
   reopens it when that no longer holds). What happens to a ticket that failed is the judge's
   call (step 3): retry, retry with a different approach, split it, or drop it (left blocked with
   a comment, for a session started by hand). No Ask Alex ticket (Alex, 2026-11-18: "don't ask me anything. Make every call
   yourself with your recommended default, write it down"). The work notes tell each session the
   same: decide with its recommended default and write it down; an `Ask Alex:` ticket only for
   what needs Alex's hands or money, or what the project's CLAUDE.md reserves for him.
   Alex pressed Stop, or archived the task: the ticket goes back to open and is not started again
   for 7 days. Ticket closed elsewhere before its run began: the queued task is archived.
2. **Hold** (quota.py): out of usage, or 90% of the weekly plan used (the reserve), and nothing
   starts this tick. Reconcile still runs.
3. **Judge**: one `claude -p` call (sonnet, no tools, about 2 cents) gets the facts as JSON:
   - plan usage (the week's used % and the 5-hour window) and quota.py's state (reserve
     headroom, tasks paused for approval). Pace (projected %, on/over pace) is left out on purpose:
     it is display-only and never a reason to hold or start fewer (Alex, 2026-11-18, todo 9f01)
   - what is running, and the free slots under `max_parallel`
   - every eligible project with its ready tickets (priority, age, type, and `last_comment`: the
     latest comment that is not the worker's own, dated, trimmed to 240 characters) and, for
     tickets that failed before, what each run said; dormant projects are marked. The judge is told
     not to start a ticket whose latest comment parks or defers it ("build nothing more until ...")
     unless the facts show the condition holds (MTD-gd1uby)
   - `in_progress` tickets untouched for a day with no worker session (stale candidates)
   - projects whose blocked tickets are due a re-check
   - the last outcomes in the log, this week's spend per project, what Alex did lately (top-level
     tasks he added or completed in the last two days)
   - the old settings as `hints`

   It answers with JSON: `start` (tickets, each with a one-line `why` and an optional `approach`
   for a retry done differently), `split` (a session that breaks a too-big ticket into smaller
   ones), `drop` (stop retrying: blocked with a comment), `release` (a stale ticket back to open),
   `review` (projects to re-check), and `hold` (why nothing more starts now). Only tickets and
   projects offered in the facts count. It leans towards proceeding: stalls are worse than
   spending.

   Unchanged facts (same tickets, running set and 5%-band of usage) reuse the last decision for an
   hour instead of asking again. If the call fails or answers nonsense, the **fallback** decides
   with the old rules: `backlog_per_day` a day (never scaled by pace), `backlog_parallel` in flight with one per
   project, release after `backlog_stale_h`, drop after `backlog_max_tries` failures, review the
   longest-unreviewed project. Each decision's reason goes into the run log, the ticket's comment,
   the task's notes and `todo backlog`.
4. **Apply**: started tickets become ordinary Claude tasks. Ready = status open, no open blocker, not
   an epic, not `Journey J<n>:` or `Watch: watch on adb ...` (the watch-adb-deploy job's), and an
   `Ask Alex:` one only after Alex answered it (the run then carries out his answer; the judge sees
   it with an `answered` field, "by Alex <date>: <answer>", is told it is Claude's work now and to
   start it ahead of other work of its priority; the fallback starts answered ones first. MTD-ry4jdh:
   before that the judge held them as "needing Alex" and answers sat 3-8 days). Not parked: a
   ticket whose latest comment (other than the worker's own) starts with "Parked" is never ready
   (see "Parking a ticket"). A `Watch:`
   ticket is worked once open: the review reopens one when what it waited for happened. Each becomes a to-do task `<ID>: <title>`, assigned to
   claude, folder = the project, tag `backlog`, notes = how to work one ticket (WORK_NOTES); the
   ticket is set `in_progress` with a comment naming the task and the judge's reason.
   A review is a task "Re-check blocked tickets: <project>"
   (model:sonnet, tag noreview: the coordinator's review misread the first one's shell log), one in flight per project. It closes
   the obsolete or done ones, reopens those whose reason is gone, checks Watch tickets, takes the
   recommended default on Ask Alex ones that only ask a preference (closing them with a comment,
   todo 6e9b) and leaves the rest unless clearly moot; Journey tickets get comments only. It lists tickets set
   blocked, plus tickets waiting on a blocked ticket; a chain waiting in order behind open work
   (UI 2 after UI 1) is not reviewed. At most 25 per review, oldest first.

Because each ticket is a normal Claude task, the dispatcher does the rest: `max_parallel`,
quota.py's gate and runaway pause, retries of failed runs, Stop and Reply in the app, the coordinator's review. A backlog
run that ends done does not push to Alex's phone (dispatch.finish_done); a hand-back still does.

## Parking a ticket

MTD-gd1uby, 2026-11-19: four voice tickets parked 2026-11-16 with Alex's agreement ("build nothing
more until he uses voice again", a comment on each, status left open) were started by the backlog,
because the judge saw priority and age but no comments; three got built. Since then:

- **To park** a ticket: set it `blocked` with a comment `Parked <date>: <why>. Reopen when <condition>.`
  The blocked-ticket review re-checks it and reopens it when the condition holds.
- **Backstop:** a ticket left open whose latest comment (other than the worker's) starts with
  "Parked" is not ready, mechanically, so the judge never sees it. A later comment (for example
  `Unparked: <why>`) makes it ready again.
- **Softer deferrals** ("wait for X", "not before Y") are judged: each ready ticket's latest
  comment is in the facts as `last_comment`, and the judge holds it unless the condition holds.

## Settings: the switch and the hints

What stays mechanical, never the judge's call: the claims (a ticket is never started twice), the
kill switch, pause-all (jobpause stops ticks too), projects Alex set on or off by hand, projects a
managed job owns, and quota.py's hard rules (`docs/quota.md`).

| Setting (`todo settings K=V`, dispatch.json) | Default | |
|---|---|---|
| `backlog` | `on` | the kill switch: `on`, `review` (only re-check blocked tickets), `off` (nothing at all) |
| `backlog_per_day` | 10 | hint: tickets started a day (the fallback's cap) |
| `backlog_parallel` | 2 | hint: tickets in flight at once, one per project (tickets of a project can collide) |
| `backlog_review_days` | 2 | hint: how often a project's blocked tickets are re-checked |
| `backlog_stale_h` | 72 | hint (dispatch.json only): in_progress untouched this long is released |
| `backlog_max_tries` | 2 | hint (dispatch.json only): failures before the fallback drops a ticket |
| `backlog_judge_model` | `sonnet` | (dispatch.json only) the judge's model |
| `backlog_model` | `sonnet` | not a hint: the model ticket sessions run on (`sonnet`, `opus`, `haiku`, `default` = no tag, Opus). The judge may add `"model": "opus"` to a start or split for a hard ticket; a retry after any failed run goes to Opus by itself; never lowered below the setting. Reviews stay `model:sonnet`. Why and how it is measured: `docs/quota.md` "Backlog on Sonnet" (todo zcm5) |

The judge sees the hints and may go past them when there is ready high-value work and quota to
spare, or stay under them when quota is tight. The fallback treats them as caps.

## Which projects (decided 2026-11-18)

Per project Alex can say `todo backlog project <folder> on|off|default`
(`~/.config/magic-todo/backlog.json`; `PUT /api/backlog/projects`). Without a choice:

- **magic-todo: on.** Alex asked for it.
- **Hidden in the Pebble view: off.** He hid it.
- **Owned by a managed job: off.** A job (`todo job list`) whose `tickets` folder (else its cwd) is
  in the project already works it and reacts to Ask Alex answers there; a second worker in the
  same folder would collide. Test jobs (`zz…`) don't count.
  The reverse holds too: in a project the backlog works (magic-todo, or one set on by hand, while
  `backlog` is on) no managed job owns Alex's answers (`backlog.takes_answers`, asked by
  `jobtrig.answer_owner`); the judge starts them. MTD-ry4jdh: the weekly `orphans` scan, whose folder
  is magic-todo, was counted its "only managed job", got MTD-lzci3z's answer, ended done without
  acting on it, and the answer counted as seen.

Per project at once: up to its `.todo-parallel.json` `max` (`max_at_once` in the judge's facts; extra jobs
run in Sapling shares, `docs/parallel-jobs.md`), else one. The judge fills a project up to that with tickets
that don't obviously touch the same files; the fallback rules do the same by count.
- **Active: on.** A ticket made or closed in the last 14 days: a project being worked with Claude,
  whose tickets are written for Claude sessions. Comments and status changes don't count, so the
  worker's own claims and reviews never keep a project awake.
- **Dormant: off.** Nothing made or closed in 14 days: likely parked or abandoned, and its tickets
  may be stale. Turn one on by hand to have it worked.
- `ZZ test …` tickets are worked only in a project set on by hand (a test project).

Run `todo backlog` to see each project with its state and the reason.

## Status

`todo backlog` / `GET /api/backlog` (read-only, no pb calls): the switch and the hints, how many
started today, the judge's last decision (judge or fallback, when, its hold line, its error if it
failed), every project (on/off, why, dormant, ready and blocked counts, last review), the claims in
flight with their tasks, failures, skips and the recent log with each decision's reason. No app screen yet: the UI rebuild (MTD-08toew) can show it.

State: `~/.local/share/magic-todo/backlog.json` (claims, failures, skips, reviews, launches per
day, the judge's last decision and its facts' signature, log); a lock file beside it keeps ticks one at a time.

## Why this shape

- **Tasks, not a second runner.** Making each ticket a to-do task reuses every guard and every
  app surface the dispatcher already has (visible, stoppable, replyable, retried, quota-gated),
  and survives the web2 rewrite because nothing here is in the app.
- **A judge, not numbers.** Fixed caps either stall a week with quota to spare or start work that
  should wait; one cheap call weighs the facts each tick and says why. The fallback keeps the old
  numbers so a broken judge never stalls or floods the backlog. One ticket per project is the
  judge's default too (it may run clearly independent ones together).
- **Its own timer, not part of todo-dispatch.** pb is slow (about a second a call); the dispatcher
  poll must stay quick. Ten minutes is fast enough for a backlog.
