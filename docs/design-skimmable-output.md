# Skimmable Claude output, and one find / filter / chat on every surface

Written 2026-11-18 for todo task cyfk. Alex, in chat wq17:

> one big problem i've been having is getting lost in the long claude outputs in projects. i want it to be
> easier to get to the parts i care about/have to expand to see nonsense i shouldn't probably bother reading.
> we should also have filter/search experience be very uniform. anything i'm looking at i should be able to
> filter/search/open a claude chat about. maybe claude outputs need to tag things as artifact or commentary
> idk, something like that, so ui can show selectively. think broadly, that's just a vibe.

He then said: make every call, write it down, ship a working MVP. This extends `docs/design-ground-up-ui.md`
(the ground-up rebuild, epic MTD-08toew); it does not compete with it. Section numbers like 4.4 refer to that
doc. What is built is marked **Built**; the rest is filed as tickets under MTD-08toew (section 5 here).

## 1. What is actually long

Measured on the live store, 2026-11-18:

- 307 tasks carry a Claude result. Average 1,620 characters, the longest 3,535 (the store caps at 4,000);
  177 are over 1,500 characters, which is more than a phone screen.
- Long results already have a shape, by habit: a first sentence, then bold lead-ins such as
  `**What changed**`, `**Decisions I made:**`, `**Still missing:**`, `**For you to listen to:**`,
  `**Real run:**`. Only 18 use `#` headings. The app shows the first one or two sentences and folds the
  rest under one "Details" (todo ezww), so "what you must do" is folded together with "how I checked".
- Notes average 410 characters but 29 are over 4,000: every result and question is copied in as a
  `[date Claude] …` paragraph. The task page folds those into "N notes from Claude" (UI 8), and a
  Claude task's transcript turns them into messages (UI 9), where every older message is drawn in full.
- Pebble ticket comments are drawn in full in the ticket frame (UI 9), and closing comments are as
  long as results.

So the problem is not that output lacks structure. It is that the one structure the app knows is
"headline, then everything", and the parts Alex must act on are buried in "everything".

## 2. Decisions

### 2.1 The brief: one shape for anything Claude writes

A **brief** is what the app makes of a piece of Claude's text: a gist and an ordered list of parts, each
with a kind. The kinds are few, chosen by what Alex does with them, not by what they are about:

| Kind | Means | Drawn | Recognised headings (case-insensitive, `##` or bold lead-in) |
|---|---|---|---|
| gist | the first sentence or two | always, first | (the opening paragraph) |
| `you` | what Alex must decide, do, answer, check, listen to | open, first after the gist, accented | For you, Needs you, You need to, Your call, To decide, Decide, Questions, Ask Alex, Action needed, What I need, For you to … |
| `next` | what will happen by itself, and when; what is still waiting | open | Next, What happens next, Still missing, Waiting on, Follow-up, Queued, Will happen, Later |
| `changed` | what changed: commits, files, settings, tickets | open, first 3 lines then "N more" | Changed, What changed, What I did, Done, Committed, Commits, Files changed, Fixed |
| `files` | the ARTIFACT lines | the existing Files list, unchanged | (ARTIFACT lines) |
| `more` | everything else: how it was checked, the decisions Claude made, numbers, caveats | **folded, one line per part showing its heading** | any other heading; untitled prose after the gist is "Details" |

Why these and not "artifact vs commentary": an artifact already has its own line and list (ARTIFACT,
MTD-xgwht3). What gets lost is the *call to action* and *what is coming*, not the files. The split Alex
asked for, "what I care about" vs "what I may skip", is exactly open vs folded.

Folded parts keep their headings. "▸ Decisions I made  ▸ Real run  ▸ Tested against what you told me" is
itself a table of contents, so skimming the folds is a few words, and opening one is one tap.

**Where the brief comes from: parsing at read time, from a prompt convention.** Calls made, with what was
rejected:

- **The dispatcher asks for the shape** (Built). The "How to finish" block of every dispatched task
  (`magictodo/dispatch.py`) now asks for the first line, then optional `**For you:**`, `**Next:**`,
  `**Changed:**` parts, then anything else under its own short bold heading. It is a convention, not a
  format: a result that ignores it still parses.
- **The parser recognises the habit Claude already has** (Built), so the 307 old results get briefs with no
  rewrite and no cost. One parser per side, `magictodo/brief.py` and `web2/src/lib/brief.ts`, with shared
  cases in `tests/cases/brief.json` (the way the filter language is done).
- **Not stored.** The brief is computed from the result text wherever it is shown. Nothing to migrate, and
  a better parser improves every old result at once.
- **Rejected for now: structured result fields** (JSON in the final message). The final message goes to
  Alex's phone and into notes as text; a second format to keep in step with it is a cost with no gain the
  headings don't give.
- **Rejected for now: a cheap post-pass** (Haiku classifies each result). It costs a call per result and
  latency before the result shows. It is the fallback if the parser does badly on real results; a Watch
  ticket measures that a week after the prompt change (5.4).
- **Rejected: tagging blocks in the stream.** The steps are already folded per stretch (UI 9) and nobody
  reads them by default; tagging them would not shorten the part Alex does read.

### 2.2 Folding: the same rule for every long text

One rule, everywhere Claude's text is drawn: **the newest piece opens as its brief; every older piece is
one line (its gist) and opens on tap.**

- **Result / the last Claude message of a transcript** (Built): the brief: gist, `you`, `next`, `changed`
  open, `more` parts folded by heading.
- **Older Claude messages in a transcript** (Built): one line, the gist, with "▸ more" when there is more.
  Tapping opens that message's brief. Alex's own messages stay whole (they are short and his).
  Only in a job's transcript, and only when the page is drawn (todo f48k, 2026-11-26): a chat's messages
  are the conversation and all stay in full (only the work between them folds), and a message Alex had
  on screen in full never folds when a newer one arrives; it is a gist the next time the page opens.
- **Task notes** (UI 8 already folds Claude's entries into "N notes from Claude"; Built here: inside that
  fold the entries are newest first, each its gist line, opening to its brief).
- **Pebble ticket comments** (Built in UI 17b): the newest comment as a brief, older ones as gist lines,
  the description open. Oldest first, as a conversation reads, so the brief sits last, nearest the answer box;
  at most 5 older lines, the rest behind "N earlier".
- **History details** (Built in UI 17b): a change that carries long text (a note added, Claude's result, the
  notes a task was added with: `detail` on each `/api/history` row) shows it under the row as one gist line
  that opens to its brief.
- **Chats** (Built through the transcript): a chat is a transcript, so the same rule holds. The newest
  answer is the brief.
- **Steps**: already folded per stretch of work (UI 9). Unchanged.

A **Show all** control in the conversation's header opens every fold at once (and is what find does to the
folds that hold a match, 2.3). It is per view of the page, not remembered.

### 2.3 Find, filter and chat: one rule for "anything I'm looking at"

Everything on screen is either a **list** (an engine view, 4.1) or **one item** (the frame, 4.4). The two
verbs Alex named work on both the same way:

| | On a list | On one item |
|---|---|---|
| Find (`/`, the line) | narrows the view, `n of m` (UI 13) | finds inside it: matches highlighted, every fold holding a match opens, `n of m`, Enter/↓ next (UI 13b) |
| Filter (terms in the line) | `key:value` chips narrow the rows (UI 13) | `part:you`, `part:changed`, `from:claude`, `from:me`, `has:file` narrow the conversation to those messages and parts (UI 13b) |
| Chat about this (`Shift+C`) | about the view: its name, its query and the ids it shows (UI 15b) | about the item; on a part's header or a text selection, about that passage, quoted (Built for a part; selection in UI 15b) |

So "every list" means every list is an engine view with the line: Tasks, Today, Claude, Chats (UI 11),
History and tickets (UI 17), and a new **Files** view (`kind:file`, every ARTIFACT across tasks and jobs,
Built in UI 17b: `#/files`, `GET /api/artifacts`, `todo files`). Runs are not a separate list: a run is the conversation of its task, so the Claude view is the
list of runs.

Chat about a passage (Built): a brief's part header has a Chat button; it starts a chat about the task with
the part's text quoted (`todo chat --about <id> --quote "<text>"`, `quote` on `POST /api/chats`). The chat's
prompt says which passage Alex is asking about; the chat's title is still what he typed.

### 2.4 The CLI sees what the app sees

`todo brief <id>` (Built) prints the gist and the open parts, and the folded parts as one heading line each;
`--all` prints every part, `--json` the structure. Parity: there is no new API route (the app parses the
result it already has); `todo chat --quote` matches the new `quote` field.

## 3. What Alex sees (phone, a finished Claude task)

```
┌────────────────────────────────────────────┐
│ ←  Claude, Unread, 2 of 9          ↑  ↓  ⋯ │
│ ✓  Commit hook checks every commit         │
│ done   house-model   $1.20   18 min        │
│                                            │
│   you     Make the hook check amends too.  │
│   ▸ 41 steps, 2 files                      │
│   Claude  The commit hook now checks every │
│           new commit, including amend…     │
│   ┃ For you                                │  accent bar: what he must do
│   ┃ Use scripts/land.sh to bring work in…  │
│   Next   nothing queued                    │
│   Changed                                  │
│     • scripts/pre-commit.sh: tests the …   │
│     • scripts/land.sh: new …               │
│     • 3 more                               │
│   ▸ Decisions I made                       │  folded, heading only
│   ▸ Real run                               │
│ Files   land.sh                            │
├────────────────────────────────────────────┤
│ Ask a follow-up…                Chat  Send │
└────────────────────────────────────────────┘
```

## 4. Not changed

The final message's first line still goes to the phone; `assignee_result` and the notes store the same
text; the 4,000-character cap stays; steps fold per stretch as UI 9 built them; nothing is stored about
the brief.

## 5. Tickets (under MTD-08toew, in chain order)

1. **Brief MVP** (this session, closed): 2.1, 2.2's Built items, 2.4, chat `--quote`.
2. **UI 13b: Find inside an item** (after UI 13, before UI 14): find and filter on one item, as 2.3.
3. **UI 15b: Chat about anything** (after UI 15, before UI 16): Chat about this on every row kind, on a view
   (query and ids in the chat's prompt: `chat.view` meta), on a text selection anywhere in a frame.
   Built 2026-11-18 (MTD-o673qf; decisions in `docs/design-ground-up-ui.md` 15b).
4. **UI 17b: Files view and briefs on tickets** (after UI 17, before UI 18): `kind:file` rows and a Files
   view; ticket comments and History details folded by 2.2. Built 2026-11-19 (MTD-n18ad3; decisions in
   `docs/design-ground-up-ui.md` 17b).
5. **Watch: brief coverage** (blocked until 2026-11-25): count results over 1,500 characters whose brief
   has no `you`/`next`/`changed` part and no heading. Over 30 %: build the Haiku post-pass of 2.1; else close.

## 6. Summary first on task and ticket pages (MTD-cymbmm, 2026-11-19)

`docs/design-declutter.md` principle P5 ("AI work: summary first, steps on demand"; Nielsen's reminder card for
slow AI work) applied to the brief. Built:

- **A finished Claude task leads with one card** (`web2/src/components/Summary.tsx` `SummaryCard`, split by
  `web2/src/lib/summary.ts`): "You asked" and the first line of Alex's words, the result's gist (or, when the
  result opens with a table, list or code, that opening), the `you` and `next` parts, and the deliverables
  (the stored ARTIFACT files). Copy and Open full sit on the card. It is in the frame's header, under the title.
- **Everything else waits under one Details fold** (`DetailsFold`), closed, its line naming what is inside
  ("Changed, What I checked, 41 steps, what you asked"): the "What you asked: edit" fold, the subtasks, and the
  transcript, in which the result now draws only the parts the card left out (`changed`, then every other part),
  **all open under their headings** (`RestOfResult`): the Details fold is the one level, the result's parts do
  not fold again inside it. Alex's messages, older Claude messages (gist lines) and the step folds are the
  transcript as before; they are history, not the result.
- The Deliverables section under Files is not drawn while the card shows them; attachments and "Every file it
  touched" stay.
- **When**: run status `done` with a result, and the notes editor closed. Running, queued, waiting (Needs you is
  already the lead), failed and stopped runs, chats and plain chores are unchanged. A reply restarts the run and
  the page is a transcript again.
- **Find**: Details opens by itself when the item's find line matches text inside it, or has `part:`, `from:`
  or `has:file` terms (UI 13b).
- **Tickets** (`components/Pebble.tsx` `TicketPane`): the newest comment leads as the same card, under the
  ticket's id and status line (its gist, For you, Next, and its ARTIFACT lines as links); the description stays
  open under it, since an open ticket's description is the work itself; the comments go under one Details fold
  (older ones as gist lines, the newest as its remaining parts, open). Not on an unanswered Ask Alex question:
  there the description is the question and stays first. Details is left out when there is nothing in it.

Decisions made without asking (Alex's MVP rule): `changed` goes under Details, not on the card (the ticket
named only gist, For you, Next and files; what changed is "how it got there"); the card's "You asked" is one
line, the full words are under Details; tickets keep their description open (only comments fold). Shots:
`docs/design-v2/task-claude-finished-*.png`, `task-claude-details-*.png`, `ticket-comments-*.png`.
