# How long tasks take (2026-11-15)

Alex: "let's learn to predict how long tasks/subtasks take. if we don't already, add instrumentation
to measure how long they take, backfill if possible, then work on a skill for predicting and surface
this in the app."

Code: `magictodo/timing.py` (samples, predictions, backtest), `cli_timing.py` (`todo timing / timer /
took`), `timing_api.py` (routes), `ops.start/stop/took` and `complete(took_s=)`. Skill:
`~/.claude/skills/estimating-task-time/SKILL.md`. App: the Time section on a task page, `~20m` on rows,
the Today total, and "How long?" on the Undo pill.

## What was already measured, and what wasn't

| Work | Already recorded | Gap |
|---|---|---|
| Claude jobs | every `claude -p` session in metrics.db (`claude_calls`: start, end, duration, cost, task), since 2026-11-09; the `steps` table back to the same day | none |
| Steps of a Claude job (its progress bar) | the add and done events of each subtask | no duration of its own |
| Alex's tasks | when added and when ticked | how long the doing took: nothing |

So no new recording was needed for Claude: everything is **derived** from what exists, which is also
the backfill. For Alex there is new instrumentation (below), and nothing to backfill: an add-to-done
time says when he got round to it, not how long it took.

## The measures

A **sample** is one finished piece of work (timing.Data.samples). Each has:

- **active**: seconds of work. This is the number predictions are about.
- **wall**: added to done. For a repeating chore it runs from the day it fell due.
- **wait**: for a Claude job, added to first start.

Where `active` comes from:

- **calls** (a Claude job): the sum of its run, reply and sendback sessions. Routing, review and
  billing calls are overhead and are left out.
- **steps** (a progress-bar step): the job's session time between the previous tick in that job (or
  the step's creation, if that is later) and this tick. The time is the overlap with the sessions, so
  an hour spent waiting for Alex's reply doesn't count. Steps ticked within 30 s of each other share
  the window evenly, because Claude often ticks two at once.
  - A subtask completed only because its parent was (`complete()` sweeps open subtasks along) is not
    a tick and gives no sample.
  - Undone and reverted completions are dropped.
  - `ZZ test` tasks and `/tmp` runs are left out.
- **timer / reported** (Alex): see below.

Backfilled on 2026-11-15: 104 Claude jobs and 439 steps (420 with a measurable time), plus 137 of
Alex's completions, which have a wall time only.

Measured medians: a step is about 1 min of work (p10 18 s, p90 5 min). A job is 10 min (p25 3 min,
p75 17 min, p90 26 min) and 19 min from added to done. music/piano jobs run 24 min, the rest about
9 to 10.

## New instrumentation

- **Timer.** `todo timer start X`, or the Start button on the task page, sets `started` on the task.
  Ticking it records `took_s` and `timer: true` on the done event, and clears `started`.
  `todo timer stop X` drops the timer without completing the task. A timer that runs over 12 h
  measures nothing.
- **Took.** `todo took X 20m`, the task page's "How long did it take?" chips, or the Undo pill's
  chips after a tick write a `took` event (`took_s`, `for_event`: the completion it is about). The
  newest one wins. `ops.complete(took_s=)` takes the time when the caller already knows it.
- **Estimate.** `estimate` holds the minutes someone expects the work to take. Set it with
  `todo add/edit --estimate 20m`, or with PATCH `estimate` from the app. The event that set it
  records who estimated (claude, web, cli), and calibration is kept per estimator.
  An estimate on one of Alex's tasks is his hands-on minutes, not Claude's. Calibration is kept
  per estimator and per doer: Claude's misses on its own steps and jobs never correct an estimate
  of a chore (todo sc0k, 2026-11-21: Claude's step guesses run at about a fifth, which had turned a
  1h dryer-vent estimate into 10m). Until an estimator has 5 timed tasks of Alex's, its estimates
  of his tasks are shown as given.

Columns: `tasks.estimate REAL` and `tasks.started TEXT` (migration 13).

## Predicting

`timing.Predictor.predict` tries these in order:

1. **History**: the median of the task's own last 5 samples. This is for repeating chores.
2. **Estimate**: the estimate × the median actual/estimate of that estimator on that kind of work (job,
   step, task), once it has 5 or more samples (all its kinds together until then). Until then the
   estimate is used as given.
3. **Similar**: the 8 nearest finished tasks of the same kind, by IDF-weighted title words (a step
   also uses its job's title), with a bonus for the same project. The prediction is their weighted
   median, in log space.
4. **Typical**: the median for the kind in the same project, then in the same area (`music/`,
   `devtools/`), then for the kind overall.

An open Claude job with 2 or more steps, some still open, is instead predicted as its session time so far
plus its open steps' predictions (`by_steps`, how `steps`). That beat the title-based guess (audit
2026-11-16, `docs/timing-audit-2026-11-16.md`).

Every prediction gives a 25–75% range and a `basis` sentence. For a running Claude job,
`timing.progress` gives the session time so far and the predicted time of its open steps (shown as
"about N left").

### How good it is

`todo timing --backtest` replays history: each sample is predicted only from samples that finished
before it. The error is |log2(predicted/actual)|, so 1.0 means off by 2x.

| | n | median error | within 2x | inside the range |
|---|---|---|---|---|
| Claude jobs | 101 | 1.70 | 30% | 45% |
| steps | 418 | 1.23 | 43% | 36% |

Titles carry little signal: tuning the neighbours (K, the similarity floor, the project bonus) moved
the error by less than 0.1. The length of a job's notes correlates 0.26 (log-log) with its time, but
only notes as written when the task was added count. Final notes correlate 0.78 because runs append
to them, so they leak the outcome, and the predictor doesn't use them. The step count leaks the same
way. The area matters: music jobs take 5x scratch lookups.

The biggest gain should come from estimates written by Claude when it plans a job. It knows the work
the title only hints at, and calibration then removes its bias. The dispatcher's prompt asks for
`--estimate` on every step, and the skill says how. See "Skill test" for how much this helps.

### Is it getting better? (todo dg6e, 2026-11-16)

Alex asked for graphs that show whether predictions improve over time, and raised the general
question: at wall-clock time t, what would the predictor have said about a job done at t'? Stored
naively that is a t × t' matrix. It doesn't need storing, because only two things move a
prediction over time:

- **the data** it had. The backtest replays that exactly: each item is predicted only from what
  finished before it. Nothing about the past needs to be stored.
- **the code**. `Predictor` changes only when `magictodo/timing.py` is committed, a few times.

So the matrix is (versions of `Predictor`) × (finished items). `magictodo/timing_versions.py` loads each committed
`timing.py` whose `Predictor` class differs from the one before it from Sapling (`sl cat`), plus the working copy
if that differs too. It replays each version over all of today's samples. Replays are cached per version in
`~/.local/share/magic-todo/timing-versions/`, one row per sample beside a running hash of the samples
(`timing_versions.replay`, MTD-rx4ogz). A row depends only on its own and earlier samples (the backtest is
walk-forward and its refit points depend only on the position), so a run replays only from the first sample
whose hash changed: a newly finished step sorts near the end, so that is a handful of samples. Before this the
cache was keyed on all samples, any finished step missed it, and every 15-minute `todo-timing-influx` run
spent 2-4 min of CPU replaying 4 versions × ~4,000 samples; now a run takes ~4 s. A change to `timing.py`
(for the live version) or to the walk replays that version in full once (~50 s). The live version's rows
also feed the dashboard's `backtest` points, so it isn't replayed twice. It gives two readings:

- **per version** (one row of the matrix): each version's score on the same items, so the rows
  compare the code alone;
- **as made then** (the diagonal): each item scored by the version live when it finished, which
  is what the app showed at the time, beside today's predictor on the same items. Items finished
  before the first version (2026-11-15 14:33) have none.

There is one approximation. The replay uses today's task data, so an estimate or title edited after the job
started counts as edited. That is the only way "then" can differ from what was really shown. Live logging of
each prediction at job start was considered and dropped: it would only add that difference.

`todo timing --versions [--json]`. First reading (2026-11-16): the two versions so far (11-15
14:33, 11-16 08:29) score the same on all finished work: jobs 2.35x typical miss and 40% within 2x; steps 2.2x
and 45%. The 11-16 change (predicting running jobs from their steps) doesn't show in a backtest, which only
predicts before the start. Jobs finished since the predictor existed do better: 1.86x and 55%, the same
under both versions. So the gain came from data and Claude's estimates, not from the code.

## Skill test

The held-out set was the newest 25 finished jobs and 35 random steps from the 200 newest, all from
2026-11-13 23:35 on. Each item showed only what was known when the work started: the title, the
notes as added, the project, and for a step its job and sibling steps. Sonnet estimated each blind,
with no `todo` commands, since live data contains the answers. The predictor was fit only on work
that finished before each item. The scorer and items are in the session scratchpad and aren't kept.

| Estimator | jobs: median error / within 2x | steps: median error / within 2x |
|---|---|---|
| predictor (no estimate) | 1.12 / 40% | 1.06 / 43% |
| Sonnet, no skill | 0.91 / 52% | 1.75 / 26% (steps ~3x too long) |
| Sonnet, skill v1 (reference table) | 0.94 / 52% | 1.33 / 40% (2.5x too long) |
| **Sonnet, skill v2** (start every step at 1m) | 0.94 / 52% | **0.78 / 66%** |
| skill v2 × 0.8, predictor × 0.2 (log blend) | 0.87 / 56% | 0.81 / 63% |
| no skill × 0.8, predictor × 0.2 | 0.80 / 52% | 1.49 / 37% |

- Claude beats the title-based predictor on whole jobs even without help: it reads the notes.
- On steps, an untrained Claude is worse than the predictor, because each step is a sliver of a
  session that ticks often. The skill's "start every step at 1m" fixes that.
- The predictor weights an estimate 0.8 and its own data 0.2 (`EST_WEIGHT`). That was close to best
  with the skill and much better than the raw estimate without it.
- Calibration then removes the estimator's remaining bias: after v2, actual/estimate was 0.86 for
  jobs and 0.65 for steps.
- 60 items is a small test. Rerun it once the dispatcher's own `--estimate`s pile up: `todo timing`
  shows their calibration, and the backtest scores them with the `estimate` method.

## Surfaces

- `todo timing [TASK] [--backtest | --samples [--kind K] [-n N]]` and `--json`.
- API: `GET /api/timing` (predictions for every open task, with an ETag), `GET /api/timing/stats`,
  `GET /api/tasks/{id}/timing`, `POST /api/tasks/{id}/timer {"on"}`, `POST /api/tasks/{id}/took
  {"took"}`, PATCH `estimate`, and done `took`.
  The server keeps one `Data` and its estimates (`timing.cached`), rebuilt when the store's version
  or the minute changes, by one thread at a time; requests arriving meanwhile wait for that build
  instead of each starting their own (MTD-pw99pi: that pile-up after every write held the server's
  GIL about half the time and made every request, writes included, take seconds). Similarity
  scoring sums over an inverted word index (only samples sharing a word can reach `MIN_SIM`), with
  the same floats as the full dot product: 242 open tasks went from 3.6 s to 0.8 s, identical output.
  MTD-7r1zgu (2026-11-26) cut what is left, again with identical output (checked on a copy of the
  live database, fixed hash seed):
  - A new minute with the same store version is a refresh, not a rebuild (`Data.refreshed`): the same
    tasks, events, samples and predictor, fresh session times (metrics.db, live runs, new steps), and
    only the tasks whose activity moved (and their ancestors) predicted again (`_moved_estimates`);
    about 0.1 s instead of 1 s. Choice: a session that ended in that minute adds its sample at the
    next store change (its completion is one), not at the minute.
  - A rebuild after a write reads only what changed: task dicts are reused for unchanged rows
    (`shared_tasks`), events and step spans are read from where the last read stopped
    (`shared_events`, `shared_spans`; an erased incognito chat makes events read in full). Nothing
    in timing.py changes these dicts, so consecutive Data objects share them.
  - The predictor indexes words per kind of work, keeps each calibration median, and indexes the
    "typical" fallback groups, so it no longer scans the whole pool per prediction.
  - `GET /api/tasks/{id}/timing` uses a per-task index of samples (`Data.history`).
  - A rebuild whose samples come out unchanged (adds and edits: two thirds of the writes) keeps the
    predictor, and `_moved_estimates` redoes only the touched tasks, their ancestors and (for a
    changed task, project or activity at all) their descendants.
  - Live runs come from the runs table's `status` column, not all 5k run bodies; new step spans are
    found through the `steps_rev` index (`INDEXED BY`: SQLite otherwise scanned all of steps).
  Still a full recompute: every open task's prediction after a write that adds a sample (any done),
  since the predictor's pool changed (~0.5 s).
  Measured with a replay of ten minutes of the app open while a job works (3 settings, 3 timing and
  1 task-page fetches and 3 writes a minute, a timing refetch after each write), on a copy of the live
  database: reads 70.0 s of CPU before, 20.8 s after (timing 53.6 → 11.1 s, settings 16.0 → 9.3 s).
  MTD-tclcet (2026-11-26) then cut `GET /api/settings` (`dispatch.settings_view`), which parsed every
  task and run body each time: it reads through `timing.shared_tasks` and the new `timing.shared_runs`
  (parses only runs whose `rev` or `seen` moved since the last call), and `shared_tasks` returns the
  last result outright while the store version (and the db file) is unchanged, so settings and the
  timing rebuild after a write pay for one task read between them. Nothing in settings_view changes
  those dicts (`test_settings_view_leaves_shared_dicts_alone`). Process CPU per view on a copy of the
  live database (5.5k tasks, 4.6k runs): 0.25 s before; 0.08 s with nothing changed, ~0.12 s after a
  run write, ~0.13 s after a task write. What is left: the task rows' fetch after a task write
  (~0.05 s; tasks have no rev column to read only the changed ones), quota.spend's 30 days of
  metrics.db calls (~0.03 s) and wait_reasons itself (~0.02 s).
  Checked under MTD-4w3jqx (2026-11-27), from the "Offline alert" /timing timeouts of 2026-11-26
  (10:24, 10:56, 16:41, 16:42 Pacific): those were not a healthy server. `metrics.db` `http` shows every
  route slow then (`/api/timing` 12-28 s at 16:41, up to 90 s at 22:00, past the app's 15 s request
  timeout in `web2/src/data/api.ts`), with the box loaded (load average 28 at 16:41 and up to 360 that
  evening on 12 cores: three booksync whisper workers, emulators, gradle, a Plex transcode; swap full).
  After the MTD-pw99pi / 7r1zgu / tclcet server deployed 2026-11-27 00:32: `/api/timing` averages 0.8 s,
  at most 3.2 s, and no offline event was logged through 06:45. Left: an occasional 10-12 s
  `/api/settings` (01:38) while other routes answered in milliseconds, so a wait inside settings_view,
  not CPU. A view over 3 s (`dispatch.SLOW_SETTINGS_S`) now prints `slow settings_view N s: runs=..
  tasks=.. usage=.. pace=.. history=.. quota=.. waiting=.. rest=..` to the server journal (`journalctl
  --user -u magic-todo.service | grep 'slow settings_view'`); the offline analysis sees that line too.
- App: see web2. The Time section is on the task page, a muted `~20m` sits on open rows (not on
  Claude's steps), Today shows the total work due, and the Undo pill offers "How long?" chips.

## Dashboard

Grafana: **http://desktop.example.ts.net:3000/d/magictodo-timing** (tailnet; also `http://desktop:3000/...` and
on the LAN at `192.168.1.40:3000`). Default range: the last 7 days; refreshes every 15 min.

The app links to it from a task's Time section ("How good are these guesses?"). Panels: jobs finished, median job and step, total Claude work, and backtest within-2x rates (top row); work time
of each finished job and step with the daily median (log scale); predicted vs actual scatter per item (backtest:
each predicted only from what had finished before it), coloured by when it finished (plasma: dark purple oldest,
yellow newest), with a dashed y = x line and, beside each, an R² panel (todo 4h0x, 2026-11-18): on log predicted
vs log actual, "R² vs y = x" = 1 − Σ(log actual − log predicted)² / Σ(log actual − mean)² (1 = all on the line, 0 =
no better than one guess for everything, negative = worse), and "r² of the fit" = squared correlation (ignores a
constant bias; high fit with low R² vs y = x means a recalibration would help). Log space because both axes are log
and misses are factors. Both over the dashboard's time range; first values (last 30 days): jobs −0.13 / 0.07,
steps 0.03 / 0.14; typical miss factor and within-2x rate, rolling over the
last 20 predictions; typical miss as predicted then vs today's predictor, for jobs and steps, and each
predictor version's score (both from "Is it getting better?" above); actual/estimate per item and per estimator; and Claude jobs per project (count, median,
total).

**Data path: pushed to InfluxDB on a timer**, the same way the house's other dashboards get their data (one
Influx v2 instance, Flux datasource `InfluxDB`). A Grafana SQLite datasource on metrics.db/todo.db was the other
option. It was rejected because samples aren't stored anywhere: `timing.Data` derives them from events and
sessions, and the backtest replays the predictor, so SQL alone can't produce them.

- `bin/todo-timing-influx` (`magictodo/timing_influx.py`), run every 15 min by `todo-timing-influx.timer`,
  rebuilds the samples, `timing.backtest_rows` and the predictor versions, and syncs the `sample`, `backtest`,
  `as_made` and `version_score` measurements in the `magictodo` bucket. It writes every point (about 12,000 by
  2026-11-26; Influx overwrites a point with the same series and time) and deletes only the points the last
  run wrote that are gone now. A point counts as gone when its tags, time or set of fields changed. Each of
  those deletes covers one second and names every tag. The last run's keys are in
  `~/.local/share/magic-todo/timing-influx-keys.json`. If that file is missing, nothing is deleted.
  Until MTD-xis73u (2026-11-26) each run deleted all four measurements over all time and then wrote everything.
  Once the bucket held about 12,000 points, that delete took over 30 s and timed out about 3 runs in 4.
  `--full` still does it, with a 15-minute timeout, to clear out anything stale.
  The line format is in the module docstring. `--dry-run` prints the points instead of sending them.
- The dashboard is code: `magictodo/timing_dashboard.py`. Change it there and run
  `bin/todo-timing-influx --dashboard`, which overwrites the copy in Grafana (uid `magictodo-timing`). Edits made
  in the Grafana UI are lost on the next upload. An XY chart panel needs `pluginVersion` set (13.2 here).
  Without it Grafana migrates the panel as the pre-11.1 format and manual series mapping comes out as "No data". `grafana-export.timer` still snapshots it into the homeassistant
  repo with the rest.
- Config (chmod 600): `~/.config/magic-todo/influx.json` (url, org `home`, bucket `magictodo`, token) and
  `~/.config/magic-todo/grafana.json` (url, user, password, datasource_uid).
