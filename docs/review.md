# Weekly review of stale tasks (`bin/todo-review`, `magictodo/review.py`)

Built 2026-11-19 for MTD-gvddsp. Alex chose option (a) on MTD-dtq8he: suggest, never change anything by
itself.

## What it does

Every Sunday at 10:00 (job `todo-review`, external, `--at 'Sun 10:00'`, timer `todo-job-todo-review.timer`)
`bin/todo-review`:

1. Reads the open tasks and every completion from the store (`store.read()`, `store.events()`).
2. Keeps the candidates (`review.gather`):
   - repeating chores with 3+ completions (judged on their rhythm: median days between completions,
     the last gaps, how late each of the last 8 completions was against its due date), or overdue now by
     7+ days or half their interval;
   - one-offs 14+ days overdue, or undated, 45+ days old and untouched for 30+ days (at most 60, most
     stale first).
   Left out: Claude's tasks and their steps, snoozed (hidden) tasks, blocked tasks, the `review` list itself.
   Housekeeper chores are in, labelled as Sam's.
3. Asks `claude -p` (Haiku, no tools at all, one turn, empty folder, no settings or MCP) for at most five
   suggestions as JSON. Prompt and rules: `review.SYSTEM`.
4. Checks each one (`ops.check_review`): a known op, a candidate task, not already suggested and open, not
   dismissed in the last 8 weeks, at most one per task. The rest are skipped (printed, and in `--json`).
5. Adds each as a task in list **`review`**, with a `review` field saying what ticking does, and notes that say
   it in words ("Tick to apply: it moves 'X' to 2026-11-21 ... Archive to dismiss.") plus Claude's reason.
6. Sends one push to `notify.mobile_app_pixel_8` ("Weekly to-do review": the count and the titles; tap opens
   the app on `list:review`). Nothing stale: "Nothing looks stale this week."

## Ticking and dismissing

A suggestion's `review` field is one of:

| op | field | ticking it |
|---|---|---|
| `every` | `"every": "5w"` | sets the chore's interval (from-completion chores reschedule from the last completion, as `todo edit --every` does) |
| `archive` | | archives the task and its subtasks |
| `due` | `"due": "YYYY-MM-DD"` | sets a new due date (not in the past; keeps a time of day) |
| `someday` | | priority low (Someday), due date and hiding cleared; not for repeating chores |

`ops.complete` applies it (`ops.apply_review`) inside the same `done` event, which also records
`review_applied` (what happened). So it works however the tick arrives (app, CLI, Keep, voice), and **undoing
the tick undoes the change**. If the target is gone (archived, done) ticking changes nothing and says so in
`review_applied`. Archiving a suggestion dismisses it: the same op on the same task is not suggested again for
8 weeks (`DISMISSED_DAYS`).

## Commands

```bash
todo-review                 # the weekly run: suggestions + one push
todo-review --dry-run       # ask Claude, print its suggestions, change nothing, no push
todo-review --prompt        # print the prompt it would send (no Claude)
todo-review --no-notify --json --model sonnet --today 2026-11-22
```

`MAGICTODO_REVIEW_MODEL` overrides the model. Each Claude call is recorded in metrics as kind `review`.
`todo job show todo-review` shows the job, its timer and last run.

## Decisions (made without Alex, per the MVP rule)

- **No tools for Claude.** The ticket said "limited to the todo CLI the way todo-nl is"; zero tools is stricter:
  Claude only answers JSON and the code validates and writes it. A suggestion can never do more than one of the
  four ops on a candidate task.
- **Haiku.** Compared 2026-11-19 on the real list (4 candidates, the list is 10 days old) and on a fabricated
  8-month history (8 chores, 6 one-offs): Haiku and Sonnet picked the same five (toilets 3w to 5w, car wash
  2w to 6w, three overdue items re-dated); Sonnet cost about $0.02 a run, Haiku about $0.002.
- **A job, not a hand-written timer.** Registering it as an external magic-todo job gives the timer, the run
  record on the Claude tab's Jobs section, health (`expect_every` 8d) and failure alerts for free.
- **Suggestions have no due date** so they don't crowd Today; the push is the prompt to look.
- **The review never touches the real tasks.** A suggestion only acts when Alex ticks it.

## Tests

`tests/test_review.py`: a fabricated history in a temp data dir (toilets every 3w done every ~5w, a gate 60
days overdue), Claude faked: the summary numbers, suggestions becoming tasks, refusals, ticking applies and
undo reverts, archiving dismisses for next week, each op.
