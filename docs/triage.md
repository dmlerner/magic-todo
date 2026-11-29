# Catch up: the backlog by importance (`todo triage`, view Catch up)

Built 2026-11-25 for todo h87e: "help Alex go through the backlog of things he should have looked at by now,
including items Claude completed for him, not just open questions. Sort frivolous nonsense from important stuff.
Items involving another human are probably more important. Tinkering projects are less important."

## What counts as backlog

- **To read**: every top-level task whose newest finished Claude run Alex has not read (`is:unread`). On
  2026-11-25 that was 584.
- **Needs you**: every task waiting on Alex (`needs:me`: tagged `needs-alex`). 26 that day.
- **Chats** (added 2026-11-25, todo 4v87): every chat whose newest reply Alex has not read. A chat's run is its
  newest turn: each reply that finishes makes it unread again, and opening the chat in the app marks it read
  (as a job's result). `is:unread` matches these chats too (a plain `is:unread`, like `is:chat`, lets chats into
  a query), so they land in Catch up's "to read" sections by tier; `todo triage` shows them as `[chat]` and
  judges them on the newest reply. The Claude tab's Unread section says `is:unread -is:chat` (migration 24):
  chats keep their own tab there, and the Chats tab shows the lime unread dot.

  Backfill that day: of 75 open chats none had ever been marked read (the app skipped chats). 63 were marked
  read because the app's request log (`metrics.db` `http`) showed the chat opened after Alex asked its last
  turn, or it was a watch chat answered on the wrist; 12 stayed unread (1 important, 2 normal, 9 someday).
  `todo read --unread ID` puts one back.

Ask Alex tickets stay on the Claude tab's Questions section; overdue chores stay on Today.

## How it is sorted

`todo triage` (`magictodo/triage.py`) sends every item not judged before to `claude -p` (Sonnet, no tools, one
turn, JSON only, 60 items a call) with its title, tags, list, the first lines of Claude's result and its
"For you" part. Claude puts each in one tier with a reason of a few words (prompt: `triage.SYSTEM`):

| tier | what | written as |
|---|---|---|
| important | another human or business involved; money with a clock or real stakes; health; legal or official; house safety | priority **Important** (`high`) |
| normal | chores, house and garden, errands, personal admin with no outside clock | no priority |
| someday | tinkering: Alex's own software and gadget projects, curiosity research, project status checks, `ZZ test` | priority **Someday** (`low`) |

One more rule, added after the first run: tickets of Alex's own projects (RENT-, SLEEP-, PULSE-, MTD-, ...,
"Re-check blocked tickets") and fixes to his own jobs are **someday** even when the project is about money,
health or taxes, unless the result asks him to do something real outside it (pay, buy, sign, reply to a person,
a deadline). Without it the first run put 65 in Important, many of them FIRE-model and sleep-research code
tickets; with it, 34, nearly all payments, purchases, insurance, a return, health and people.

These are the same rules as the 2026-11-15 importance backfill (`docs/importance-backfill-2026-11-15.md`), so
the tier lives in the priority field Alex already uses: no new field, and Today's Important section, sorting
and dispatch order all follow it.

- **Alex's own priorities win.** A task whose priority he set or cleared by hand (an edit from the app, Keep
  or HA) is never judged or changed. A priority a Claude session set on its own task is judged again once.
- **Judged once.** Every verdict, normal ones too, is kept in the store's meta table (`triage`), so a run only
  asks about new items.
- **Undoable.** Each change is an `edit` event with source `claude`: `todo revert EVENT_ID`, or set the
  priority back in the app (that then counts as by hand).

## Where Alex sees it

- **App: Catch up** (built-in view, pinned last, inbox icon, `g u`; `#/catchup`). Sections in order:
  Important: needs you, Important: to read, Needs you, To read (10 shown), Someday: needs you, Someday: to read
  (5 shown each, "Show all" for the rest). Its badge counts Important: to read. Opening a result and reading
  it marks it read, as on the Claude tab.
- **CLI:**

```bash
todo triage                 # judge new items, then list: important, normal, someday (10 shown; --all for every one)
todo triage --no-judge      # only list
todo triage --dry-run       # judge and print, change nothing
todo triage --read-someday  # mark the Someday results read, except ones whose result has a For-you part
todo triage --rejudge       # judge every item again (after changing the prompt)
todo triage --limit 40 --model haiku --json
```

## Running by itself

External job `todo-triage`, every hour (`todo job show todo-triage`). A run with nothing new costs nothing (no
Claude call). Each Claude call is recorded in metrics as kind `triage`. On 2026-11-25 the first run judged 605
items in 11 calls (about $0.60, 3 minutes); after the prompt change `--rejudge` did it again. Result: **34
important, 30 normal, 547 someday** (hand-set priorities included).

## Known quirk

A needs-you row in the app shows when the task last changed if its run has no finish time, so the priority edit
made those rows read "N min ago" on 2026-11-25. Ticket MTD-dwi8um.

## Decisions (made without Alex, per the MVP rule)

- **Reuse priority, not a new field.** The importance backfill already made Important / Someday mean exactly
  "people and money" / "toy projects". A new field would have needed a query word in both engines and a column.
- **Sonnet, not Haiku.** The call is cheap at this size (about 0.1 cent an item, once) and the line between
  "tinkering" and "a person rides on it" needs judgment.
- **Nothing is marked read by itself.** The tool sorts; clearing Someday is a deliberate `--read-someday`, and
  even that keeps results that ask Alex something.
- **No push.** The badge on Catch up and the existing Claude-tab badge are the prompt; another daily push
  would be noise.
- **Chats count once read is possible** (todo 4v87): a chat with a reply Alex hasn't opened is backlog like an
  unread result. Judged once, on the reply that first put it in the backlog; a later reply keeps that tier.
  A watch chat read only on the wrist stays unread in the app until opened there (the watch does not mark it).
- **Not in Catch up:** Ask Alex tickets (Claude tab, Questions) and overdue chores (Today) already have homes.

## Tests

`tests/test_triage.py`: a temp store with fabricated finished runs, chats and waiting tasks, Claude faked: what counts as
backlog (unread chat replies included, shown in Catch up and not the Claude tab), tiers written to priority once, hand-set priorities left alone, dry run, `--read-someday`, a failed call,
and migration 23 seeding the view.
