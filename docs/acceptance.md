# Acceptance (v2): the brief, end to end, on the live system

Checked 2026-11-09 23:41 to 2026-11-10 00:02 (ticket MTD-3hk7hy), against the running services, the real
database and the live URL `https://desktop.example.ts.net:8445/`, after the v2 rebuild (SQLite store,
capture, live Claude runs, `web2/` app, Pebble view, Stop). Test tasks were titled `ZZ test ...` and archived
afterwards; the Pebble test was a `ZZ test Ask Alex` ticket in this repo, closed afterwards. Claude runs
used haiku. `pytest`: 216 passed, 11 skipped (the live tests below); the 11 opt-in live haiku tests (`MAGICTODO_LIVE_CLAUDE=1
tests/test_nl_live.py`): 11 passed. The v1 check this replaces is in `_archive/docs/acceptance-v1-2026-11-09.md`.

**Result: everything testable without Alex passes.** Four problems turned up and were fixed (below).
What still waits on Alex's own hands is at the end.

**Since 2026-11-12 (todo task njqt):** Claude no longer tidies captures or applies them as commands;
the rows below that show todo-nl refining a capture (`refined`, `applied`, `dismissed`, capture Undo,
"I cleaned ... toilets" by Keep line or Assist) record the system as it was then. A capture is now
saved exactly as typed (Keep lines due today), and `todo-inbox` no longer exists.
**Since 2026-11-16:** the To-do Keep mirror is retired (todo sxqc); the Keep rows below record it as it was. The housekeeper note still syncs.

## The toilet case, through every surface

Seven tasks `ZZ test v2 toilets <surface>`, every 3 weeks, due 2026-10-26: 14 days overdue on 2026-11-09.
Each was completed through one surface between 23:42 and 23:46. Expected: next due 2026-11-30 (completion +
3 weeks, not 2026-11-16), hidden until then. **7 of 7 gave 2026-11-30.**

| Surface | How | Evidence |
|---|---|---|
| CLI | `todo done 496q` | `done; next due 2026-11-30 ... hidden until 2026-11-30` |
| App, phone size, live HTTPS URL | Headless Chromium 412×915, login link, tapped the circle | Toast `Done · next due Nov 30, in 3 weeks` with Undo; service worker in control, no horizontal scroll, no console errors |
| Keep, tick | `keep update <To-do> --check "ZZ test v2 toilets keep-tick"` | `keep.log` 23:43:32 `completed ... next_due 2026-11-30`, line removed |
| Keep, added line (what "Hey Google, add ... to my To-do note" does) | Line `I cleaned ZZ test v2 toilets keep-line` | Captured 23:44:34 as `zp79`; todo-nl ran `todo done tjrs` and archived the capture; the note then held no copy of the line and lost the task's line at 23:45:41 |
| HA Assist | `POST /api/conversation/process` `todo I cleaned ZZ test v2 toilets ha-assist` | Assist "Okay"; captured (source `ha`), todo-nl `todo done n6pj` + `todo archive 1s1q`, status `applied`, phone notified |
| `rest_command.magictodo_done` | `{"id": "3b3h"}` | HTTP 200 |
| HA notification button | `mobile_app_notification_action` `MAGICTODO_DONE_azen` (docs/ha.md) | Event fired, 200; task at 2026-11-30 |

## Every sentence of the brief

| # | Brief | Result | Evidence |
|---|---|---|---|
| 1 | "a magic to-do list" | Pass | `magic-todo.service` running; `todo-keep.timer` (1 min), `todo-inbox.path` + timer, `todo-dispatch.path` + timer, `todo-snapshot.timer` all active, none failed. |
| 2 | "Google Keep as the front end, but I am open to other front ends", "tasks.org" | Pass | Own app plus the two-way Keep mirror. tasks.org feel: repeat after completion, hidden until due, subtasks, Not today. |
| 3 | App on phone, tablet, desktop | Pass here, **waits on Alex's devices** | Live URL at 412×915 (toilet row above; offline row below), 1440×900 (Stop row). Installing it on his phone and tablet: **MTD-3rira1**. |
| 4 | Keep integration | Pass | Due tasks appear as lines (`keep.log` 23:42:28 added 3), a tick completes, a task completed elsewhere loses its line, an added line is captured once and not duplicated, Claude's jobs stay off the note (seams below). |
| 5 | "every 3 weeks ... if I miss by 2 weeks ... it'll still be 3 weeks" | Pass | Toilet table: 7 of 7. |
| 6 | "tasks get assigned to Claude sessions" | Pass | Claude rows below: live job with subtasks and a reply, parallel runs, Stop, "have Claude ..." capture. |
| 7 | "Data should live in Google Drive" | Pass | After the 23:44:40 change, Drive (API) had `tasks.json` 48318 B, `events.jsonl` 95088 B, `todo-backup.db` 249856 B modified 07:44:40Z, the same sizes as local, within a second. Snapshot below. |
| 8 | "Use the Start Project skill" | Pass | Done 2026-11-09. |
| 9 | "Home Assistant integration" | Pass | Sensors read `/api/summary`; `rest_command.magictodo_done` and both notification buttons above and below; morning notification below. |
| 10 | "talk to it through Google Assistant" | Pass by text injection, **waits on Alex's voice** | HA Assist and Keep-line routes above and in Capture. Spoken phrases on his speakers and phone: **MTD-4q8kyv**. |
| 11 | "add subtask to polish the widgets to task things to polish" | Pass | Live haiku test `test_capture_subtask` (moved under the task, no "add subtask" title); the same phrase through both voice routes in v1's check. |
| 12 | "phrase gets recorded and then dealt with in ... claude -p" | Pass | Every phrase is a task first (Capture), then `nl.log` records the commands, each `allowed: true` through `nlguard`. |
| 13 | Alex's chores in the list | **Waits on Alex** | **MTD-a6k09s**, then MTD-ii7y0w loads them. |

## v2 rows

| Area | Result | Evidence |
|---|---|---|
| Capture: plain chore | Pass | `zz test buy more potting soil` → `refined` in 5.6 s: `Tidied: "ZZ test buy more potting soil" (capitalised)`. |
| Capture: "every 3 weeks" | Pass after fix | `zz test clean the gutters every 3 weeks` → `refined` in 10 s, repeat 3w, title without "every". It had **no due date**, so it would never come due: fixed (below). Re-run after the fix (00:00:16): `refined` in 6 s, repeat 3w, **due 2026-11-10** (today). |
| Capture: chit-chat | Pass | `what is the weather like today` → `dismissed`, archived: `Archived: not a to-do (...)`. Also `what's up claude, how are you doing` → `dismissed` (4 s). |
| Capture: done-report + Undo | Pass | `ZZ test v2 water the ferns` (every 1w, due today); capture `I watered the zz test v2 ferns` → `applied` in 6 s: `Done: "ZZ test v2 water the ferns". Next due Nov 17`, capture archived. `POST /api/capture/{id}/undo` → 200, capture `undone` and unarchived, ferns back to due 2026-11-10 with no hide date. | |
| Capture: "have Claude ..." | Pass | `zz test v2 have claude write the word hello into hello.txt` → `refined` in 4 s: `Tidied: "Write the word hello into hello.txt", for Claude` (assignee `claude`). todo-dispatch started it at once (path unit) and it finished 8 s later: `Created hello.txt containing "hello"`. | |
| Claude job watched live, subtasks, reply | Pass | Job `265s` (haiku, due today), followed on its page at 412×915 with no reload: running in the app 1.7 s after `todo add`; the Now card showed each Bash call; subtasks appeared 0/3 → 1/3 → 2/3 with "Working" on the open one; at 39 s **Claude needs you** with its question; answered "green" in the app; the reply turn ran on the same session and finished at 43 s: result `Wrote "green" to colour.txt`, 3 of 3 subtasks ticked, no console errors. |
| Parallel jobs | Pass | Two jobs added together (`sleep 25`, then `ok.txt`): both `running` at 00:00:38 in their own units (`todo-dispatch-run-ajcc`, `todo-dispatch-run-rsf1`), both `done` at 00:01:12. | |
| Stop | Pass | Job `pzyr` (count to 200, `sleep 3` a number) on its page at 1440×900: running, then **Stop** and the confirm: status `stopped`, feed step "Stopped by you", toast "Stopped · the task is yours; reply to pick it up again", reply box kept. `todo-dispatch-run-pzyr` inactive, `count.txt` stayed at 2 lines over the next 8 s, task taken back (assignee none, no `needs-alex`), `poll --dry-run` starts nothing. | |
| Pebble view | Pass | `ZZ test Ask Alex: acceptance check of the Pebble view` (MTD-0ubeve, blocked) showed in the app at 412×915 under the `magic-todo` group with its recommended answer; **Use the recommended answer** wrote `Alex (in the to-do app): Go with your recommended default: yes, it works.` and set it `open`. Closed afterwards. The badge counted 56 (55 asks over 25 projects + the handed-back plant-chandelier job). |
| Drive export | Pass | Row 7. Every committed change rewrites `data/` (`.export.json` 23:44:40). |
| Snapshot | Pass | `bin/todo-snapshot` → `data/snapshots/2026-11-09.4/` (`tasks.json`, `events.jsonl`, `todo-backup.db`); `todo restore` into a temp dir: 72 tasks (10 open). `todo-snapshot.timer` next 03:32. |
| Offline, writes queued (MTD-khk7q7, 2026-11-11) | Pass here, **phone check waits on Alex** | tests/test_web.py `test_offline_changes_are_sent_when_back`: Chromium at 412×915, network cut, reloaded from the worker; ticked a 3-week chore, captured a line, wrote a note; reloaded offline: all three still shown, bar "3 changes saved here"; network back: the server has one completion dated at the tick's time, next due +3 weeks, the captured task (pending for todo-nl), the note. `test_offline_tick_of_a_task_done_elsewhere_is_refused`: ticked offline and in Keep: one completion, the app shows "couldn't be applied". Same by hand on his phone in airplane mode: see Waiting on Alex. |
| Offline, read-only (superseded by the row above) | Pass | Live URL, 412×915: list saved (`mt2.snapshot`), went offline and reloaded: the worker served the shell, bar `Offline · last known list, from 23:49`, capture disabled ("Offline: can't add right now"), ticks inert (`aria-disabled`, click ignored); back online the bar went away by itself. |
| Service worker update from v1 | Pass | `test_service_worker_replaces_v1_cache` (installs v1's worker and cache, then loads v2: one `mt2-` cache left); live `/sw.js` deletes `mt-shell-v1`; the live browser had one cache `mt2-d3ad24b89292`. `test_installable` passes (Chrome's own check). |
| Morning notification | Pass | While job `265s` (due today, assigned to Claude) ran and chore `ZZ test v2 morning chore` was due, `script.magictodo_notify_due` (the 09:30 automation's action) sent, per its trace: title `To-do: 1 due`, `• ZZ test v2 morning chore`, buttons `Done:` / `Not today:` on the chore only. Then `MAGICTODO_SNOOZE_bzqg`: `To-do: nothing due` / `Not today: ZZ test v2 morning chore. Back Tue Nov 10.` |
| Reboot safety (not rebooted) | Pass | Installed unit files are identical to `systemd/`; the server, both path units and four timers are `enabled` (`WantedBy` default/timers); linger on; `tailscale serve` :8445 is in tailscaled's state (`--bg`); `web2/dist/` is committed, so nothing builds at boot. `systemd/install.sh` now also makes the venv, turns on linger, and lists what a fresh machine still lacks (docs/install.md "A fresh machine"); rerun here, it changed nothing and listed nothing. |
| Stale references | Pass | No code, unit, HA file or the `todo` skill reads `data/tasks.json` or `web/` (the JSON files are exports; `migrate_v1.py` is the one-time importer). The `todo` skill described v1 dispatch (2 minutes, 6 a day, one at a time): updated. `docs/voice.md` still drew v1's "Say" box: fixed. |
| `ZZ test` leftovers | Pass | 7 completed-but-unarchived `ZZ test` tasks from earlier tickets and every task made here are archived; the open list holds only real tasks. |

## Problems found and fixed

1. **Claude's jobs showed up as Alex's chores** (commit f093275d2ee2). A dated job given to Claude ("have
   Claude ... tomorrow"), and the subtasks a run adds under its job, were in the Keep note and in
   `/api/summary` (so the HA sensors, the morning notification and "What is due"). Ticking one in Keep
   would have completed the job before Claude ran. Decision: those lists are Alex's chores, so
   `views.alexs_due()` leaves out a task assigned to Claude and everything under one; a handed-back job
   (assignee none) is Alex's again and shows. The app still shows jobs, on the Claude tab and in Today.
   Tests: `test_claudes_jobs_and_their_steps_stay_off_the_note`, `test_summary`.
2. **A captured "every 3 weeks" chore never came due** (f093275d2ee2). Capture tidies with `todo edit`, and
   only `add` had the rule that a repeating task without a date is due today. `ops.edit` now applies it when
   an undated task is made to repeat. Test: `test_making_an_undated_task_repeat_makes_it_due_today`.
3. **The notification and the HA dashboard opened the LAN http page** (`/home/you/homeassistant` commit
   <id>, dated copies `*.bak-20261109-2352-mtd-https`, `script.reload`). They now open
   `https://desktop.example.ts.net:8445/`, the URL the app is installed from, which works away from home
   too and opens the installed app.
4. **Docs**: the `todo` skill's dispatch paragraph (skill repo e238ec28d7db), voice.md's diagram, README,
   docs/ha.md and CLAUDE.md now describe v2.

## Waiting on Alex's own hands

- Install the v2 app on his phone and tablet and use it (**MTD-3rira1**; a v1 install updates itself).
- In airplane mode on his phone: tick a chore, add a line, then turn the network back on and see them
  arrive (**MTD-uai5ct**).
  Tap a real notification button there.
- Say the phrases to his speakers, displays and phone (**MTD-4q8kyv**; v2's expected results are in its
  newest comment).
- Approve the chore list (**MTD-a6k09s**), which unblocks loading it (MTD-ii7y0w).
- Two design questions with defaults: housekeeper note (**MTD-k8cp34**) and a weekly Claude review
  (**MTD-dtq8he**).

He can answer all of these from the app: Claude tab > Waiting on you. After he does, MTD-g82hul re-checks
the rows above that wait on him.

Not tested: anything audible ("What is due" spoken on a speaker), and a real reboot.
