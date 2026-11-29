# Projects and ETAs (todo c9qn, 2026-11-18)

Alex asked "status on ui overhaul?" and the answer took digging through `todo list --all`, the
MTD-08toew chain and the running job, and still had no ETA. Now one call answers "eta on X?":

    todo projects                every project with Claude work running or queued, each with an ETA
    todo projects MTD-08toew     one epic or ticket: its open descendants + what they wait on
    todo projects magic-todo     one project, in detail
    GET /api/projects[?all=1], GET /api/projects/{name}; app: #/projects (command palette "Projects")

## What a row says

- **Running**: the Claude tasks running in the project now, with time in and time left.
- **Left**: open tickets (not ZZ test, Journey, watch-on-adb or epics), queued Claude tasks, the
  longest blockedBy chain, and the project's closes per day over the last 7 days.
- **Waiting**: tickets with status blocked (Ask Alex, Watch, ...), open Ask Alex tickets he hasn't
  answered and parked ones (what the backlog leaves to him: `backlog.is_ready`; 2026-11-26), and every
  ticket behind one. They are left out of the ETA, which says so: those wait on Alex or a date, not on Claude.
- **Not worked**: a project with tickets but nothing set to start them (backlog off for it, dormant)
  shows only with `--all`, with "would take ..." instead of an ETA.

Which folder a Claude task belongs to: its run's main copy (a parallel share's root), else the
nearest `--cwd` on it or a parent, resolved to the Pebble project holding it. Claude's scratch
folders are one row, "scratch"; tasks not routed yet are "not routed yet".

## The model (choices made for the MVP)

1. **Each piece of work** gets low / mid / high seconds from the timing predictor (`timing.py`, the
   25th / 50th / 75th percentiles of the nearest finished work):
   - a running job: its prediction (by its open steps once it has some) minus the time it has had,
     at least 5 min;
   - a queued Claude task: its prediction;
   - a ticket: the prediction for a Claude job titled "<id>: <title>" in that project, which is how
     the backlog names its tasks, so past backlog runs are the neighbours. No neighbours: 20/40/90 min.
2. **Span** = max(total work / lanes, longest blockedBy chain) + 10 min per job / lanes. Lanes are the
   jobs the project runs at once (`.todo-parallel.json`, else 1). The chain counts because a ticket
   waits for its blockers to close (the UI chain is serial: 7 long in 8 tickets).
3. **Pace**: the project's closes per day over the last 7 days (one close is enough; it was 3 until
   the backtest below). Quota, the backlog's daily hint and the judge all show up there, so mid is
   never sooner than tickets / pace x `PACE_LIKELY` (0.5; 1.0 until the 2026-11-26 re-run) and high never sooner than 3x that
   (`PACE_SLOW`, 1.5 until the backtest). Queued Claude tasks are not paced (the dispatcher starts
   them at once).
4. **Shown as a range**, rounded: "6 h - 4 days (likely 3 days, by Mon Nov 23)". Low is the work
   alone at its quick end; the gap to high is mostly the pace. Not one time: the predictor is about
   2x off per job (docs/timing-audit-2026-11-16.md), and the pace swings with quota.

5. **Half done** (MTD-j1d1uh, 2026-11-19): a second range beside "all by", for half the work
   (`projects.half_eta`, `HALF` 0.5): the running pieces first, then the quickest by mid, ceil(n / 2)
   of them, their own chain, the tickets among them paced. Shown from 3 pieces of work (`HALF_MIN`).
   CLI: "...; half in 60 min - 19 h (likely 6 h)"; API: `eta.half` {low_s, mid_s, high_s, mid, high,
   likely, text}; app: a "Half done: ..." line under the ETA on the Projects screen.

## Limits worth iterating on

- A project's ETA is "every open ticket done", and that is late about half the time even now: some
  tickets sit for days or weeks while newer ones go first. The "half done" ETA beside it (5. above,
  MTD-j1d1uh) is the number to trust; nothing tried made "all by" itself much better (Backtest,
  "Stragglers").
- The pace is per project; the backlog's daily hint is shared by all projects and not split.
- A job-owned project (beancount, health/billing) is paced by its own closes; its job's schedule is
  not read.

## Backtest (MTD-maf55y, 2026-11-19)

`todo projects --backtest` (`magictodo/eta_backtest.py`, ~20 s) replays every Pebble project's log
every 3 hours: the counted tickets open then (not waiting on Alex or a date, nor behind one), each
predicted by a predictor fitted only on work finished before that moment, the blockedBy chain as it
stood, the pace from the closes in the 7 days before. Then it asks when the last of those tickets
really left the work (closed, set blocked, or deleted). A set with a ticket still open today counts as
late once its slow end has passed. Moments with no close in the 7 days before are skipped (nothing
worked the project). 1352 moments in 22 projects, Aug 9 - Nov 19; "recent" is from Nov 12, when
Claude jobs worked most tickets (308 moments, 17 projects). Moments 3 h apart share tickets, so these
are not 1352 independent tries.

What it found (inside / late = the real finish fell inside low..high / after high):

| setting | all: inside, late | recent: inside, late |
| --- | --- | --- |
| before: needs 3 closes, slow 1.5x | 10%, 89% (unpaced moments 100% late) | 22%, 77% |
| needs 1 close, slow 1.5x | 23%, 76% | 34%, 65% |
| **now: needs 1 close, slow 3x** | **30%, 68%** | **54%, 45%** |
| needs 1 close, slow 6x | 39%, 59% | 70%, 28% |

- **The range was far too short.** With the pace off below 3 closes a week, the ETA fell back to the
  work alone, which was 50x too soon (a project closing 1-2 tickets a week has a backlog of weeks, not
  hours). Counting the pace from one close fixed the worst of it.
- **Pace over the full 7 days, even for a young project.** Pacing over the project's age instead
  (a 2-day-old project's closes / 2) scored worse (recent inside 40% vs 54%): projects slow down after
  their opening burst.
- **PACE_SLOW 3** doubles the recent share inside over 1.5 for about 1.6x wider ranges. 6 does better
  still but says "2 h - 40 days"; 3 is the chosen middle. Revisit with backlog-era data.
- **PACE_LIKELY stays 1.0.** The finishes that did happen came ~1.5x sooner than the likely time
  (median log2 err +0.58), but 3 in 4 sets finished after it, because of stragglers. The outcome is
  two-humped (done soon, or a straggler sits), so no one factor fits both; 1.0 is the honest middle.
- **GAP_S makes no difference** (0, 10 or 30 min move the scores by 1-3 points): kept at 10 min, the
  backlog tick it stands for.
- **Stragglers are the rest of the miss.** In magic-todo, the sets that never finished all hold one of
  a few tickets: "Later: ..." ones, "Revisit ... (2026-11-21)", and the HA voice batch created Nov 15
  that nothing has picked up. Leaving out "Later:"/dated, low-priority (P3+) and stale (> 3 days)
  tickets together (tried with the old settings) raised inside from 21% to 37% but left magic-todo 74%
  late and dropped half the moments: no simple title or age rule fixes it.

**Ticket predictions** (the second half of the report): 152 Claude jobs titled "<ID>: <title>",
each predicted as `ticket_est` would from the work before it. Median actual / predicted 1.14, 53%
within 2x, 38% inside low..high. magic-todo's run 1.32x (the "UI ~15 min predicted, ~1 h real" note
was a few big UI tickets, not the rule). Scaling each prediction by its project's earlier median ratio
brought the median to 0.92 but within-2x fell to 48%, so it is **not** applied.

**Stragglers** (MTD-j1d1uh, 2026-11-19; 1826 moments by then). The backtest rows now keep each
ticket's leave time and how many other tickets of its project closed while it sat ready ("passed
over"). Recent paced moments, today's settings (inside / late):

| ETA for | inside | late | note |
| --- | --- | --- | --- |
| all (as shipped before) | 53% | 45% | magic-todo 100% late |
| 90% of the set | 55% | 43% | |
| 80% of the set ("most by") | 57% | 42% | magic-todo 95% late |
| **half the set (shipped)** | **57%** (65% from 3 tickets) | **42%** (35%) | magic-todo 65% late |
| all, leaving out tickets passed over by 5+ / 8+ / 20+ closes | 52 / 54 / 51% | 47 / 44 / 48% | |
| all, leaving out tickets ready 3+ / 7+ / 14+ days | 31 / 46 / 52% | 68 / 53 / 47% | |
| all, pace from how fast the set open a week ago drained (exponential "last of n") | 56% | 42% | likely time 100x too slow |

- **Why "all" can't be fixed by a filter.** Of the sets formed since Nov 12, 70% still hold a ticket
  open today: beancount, house_model, drive-reorg and househunt each carry tickets that sat through the
  whole week. Dropping the sitting ones shrinks the paced time, and the rest still has its own
  straggler, so the range gets shorter and is late more often. Tickets passed over by 35+ closes
  almost never leave within a week (8%), but at 1-34 the share swings 3-56% with no trend, so "the
  judge keeps skipping it" is not a usable wait signal yet (the judge's own history starts Nov 18).
- **Half, not 80%.** Overall they score the same; half has more moments decided (fewer still waiting
  on today) and is far better for magic-todo, whose new tickets keep jumping the queue. A wider
  PACE_SLOW helps either (6x: 72% inside) at ranges of "2 h - 40 days"; not taken, as before.
- `todo projects --backtest` now prints "Half done" scores under the "all" ones (`score_half`).

Follow-ups filed: MTD-j1d1uh (stragglers, above: done) and MTD-oz7i9f (samples from parallel-job shares
are filed under the share's path, not their project: the predictor misses their project bonus).
Re-run in a week, when the backlog worker (on since Nov 18) has paced projects long enough to score.

**Re-run on the backlog week** (todo 6jfk, 2026-11-26; 2086 moments in 24 projects, "backlog week" is
from Nov 19). The report now prints a "paced, backlog" line beside "recent".

- **Open Ask Alex tickets were counted as work.** Most of the backlog week's late "all" sets held an
  Ask Alex ticket left `open` rather than `blocked` (noisedose PULSE-n71cdi / -3sa5zs, piano
  PIAN-j1gbls, dense-face DENSE-bonox7). The backlog never starts those (`is_ready`), so the ETA was
  waiting on Alex without saying so. `projects.waiting` (used by the live ETA and the replay) now
  treats an open, unanswered Ask Alex and a parked ticket as waits, like status blocked. The replay
  has no comments, so there every open Ask Alex is a wait. Projects the backlog works, backlog
  week, slow 3x: inside 29% -> 66%, late 69% -> 26% (53 moments in 10 projects once the asks are out;
  194 before, most of them the asks).
- **PACE_LIKELY 1.0 -> 0.5.** With the waits out, the likely time was 2.4x too late on the projects
  the backlog works (median log2 err +1.26; only 36% finished after it). Swept on that slice and on
  "recent" (inside / late don't move; only the likely time does):

  | PACE_LIKELY | backlog week, backlog-worked: after likely, err | recent, backlog-worked | recent, every project |
  | --- | --- | --- | --- |
  | 0.25 | 62%, -0.63 | 64%, -1.24 | 76%, -1.21 |
  | **0.5** | **47%, +0.26** | **54%, -0.29** | **69%, -0.25** |
  | 0.75 | 36%, +0.84 | 45%, +0.29 | 63%, +0.33 |
  | 1.0 | 36%, +1.26 | 43%, +0.71 | 62%, +0.75 |

  0.5 puts the share after the likely time nearest a half and the error nearest 0 where the backlog
  works. Over all history (before Claude jobs) it is too soon (79% after), which no longer matters.
- **PACE_SLOW stays 3.** In the backlog week, 3x to 8x moves the backlog-worked late share only
  26% -> 23%: the remaining late sets are one dated ticket in magic-todo ("Revisit compact_window ...
  (2026-11-21)", 13 of 14 late moments) and one dense-face moment, not a slow pace. Over "recent",
  4x would cut late 51% -> 43%, but that slice is now mostly job-owned projects the backlog doesn't
  pace (beancount, househunt, drive-reorg, health/billing, insurance: sets that never finish while
  their job is idle); not worth wider ranges everywhere.
- **RATE_MIN stays 1.** Every backlog-week moment had 3+ closes in its window, so 1, 2 and 3 score the
  same there; over all history 1 is still best (the 2026-11-19 finding).
- **GAP_S stays 10 min** (0 / 10 / 30 min still move nothing by more than 2 points).
- **Half done**, backlog-worked projects: 84% inside, 16% early, 0% late (32 moments), so its likely
  time is the one still too late (err +2.1 at 0.5x); left as is on so few moments.
- Dated tickets ("... (2026-11-21)") still sit in the set until their date; a title-date wait rule is
  the next thing to try if they keep showing up.

## Navigator (todo 1b7r)

Alex: "project navigator, home page -> projects -> sortable list of projects". MVP decisions:

- **Link**: a "Projects" entry (folder icon) in the main navigation: desktop sidebar footer above
  Settings, tablet rail above Settings, and on the phone in Browse (tap the screen title) under
  System, next to Settings, which is how the phone reaches Settings too. The phone bottom bar stays
  at four pins plus "+". The command palette entry stays.
- **Every project shows**: the screen fetches `GET /api/projects?all=1`, so idle and not-worked
  projects are listed too (the not-worked ones are dimmer). Rows expand as before.
- **Sort** (button above the list, kept per device in localStorage `mtd.projects.sort`, logic in
  `web2/src/lib/projectsort.ts`): Activity (default: running first, then queued, then most recently
  active), Name (A-Z), ETA (soonest first, no ETA last; a not-worked project's would-take ETA counts),
  Tickets left (most first), Recently active (newest first). Ties fall back to name.
- **Last activity** (`last_active` on each project in the API): the newest event in the project's
  Pebble log (`.pebble/issues.jsonl`: create, update, comment, close), in UTC; "now" while a Claude
  job runs there; null for a project with no log (sorts last). Claude task activity outside a
  running job is not counted. It reuses the log read the pace already does.
