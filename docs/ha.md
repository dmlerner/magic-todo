# Home Assistant: sensors, morning notification, dashboard

Everything lives in `/home/you/homeassistant` (HA 2025.12, container with host networking, so
`127.0.0.1:8377` is this server). Calls send `authorization: !secret magictodo_bearer` and
`x-todo-source: ha`. Voice capture (`todo <phrase>` in Assist, script `magictodo_what_is_due`
for Google Assistant) is in `docs/voice.md`.

| HA piece | Where | What |
|---|---|---|
| `sensor.todo_due` | `configuration.yaml`, `rest:` resource on `/api/summary`, every 60 s | State: how many tasks are due (including overdue). Attributes: `today`, `due_today`, `overdue`, `claude`, `titles` (list), `tasks` (list of `{id, title, due, context}`), `text`. A snoozed ("not today") task is left out until its day (verified 2026-11-09). So are tasks given to Claude and the subtasks under them (since 2026-11-09, MTD-3hk7hy): they are Claude's work, not chores. |
| `sensor.todo_overdue` | same resource | How many of those are past their due date. |
| `rest_command.magictodo_say` | `configuration.yaml` | `phrase:` → `POST /api/say` → a task, exactly as said (Claude no longer tidies it or applies it as a command, since 2026-11-12). |
| `rest_command.magictodo_done` | `configuration.yaml` | `id:` (task id, or a title the CLI would match) → `POST /api/tasks/{id}/done`. A repeating task is rescheduled from today. |
| `rest_command.magictodo_summary` | `configuration.yaml` | `GET /api/summary` with the JSON as the response. |
| `rest_command.magictodo_snooze` | `configuration.yaml` | `id:`, optional `until:` (default tomorrow; `sat`, `weekend`, `next week`, `YYYY-MM-DD`) → `POST /api/tasks/{id}/snooze`. Snooze: the task is hidden until then, its due date is left alone. |
| script `magictodo_notify_due` | `scripts.yaml` | Builds the due-list notification (`tag: magictodo-due`): a line per task with "Nd late" on overdue ones, tapping opens the app (`https://desktop.example.ts.net:8445/`, the installed one; the LAN http URL until 2026-11-09), and three buttons: **Done: <title>** on the first two tasks by due date (overdue first), **Snooze: <title>** on the first. Optional `headline:` goes above the list. Nothing is sent when nothing is due and there is no headline. If the server doesn't answer it says so. |
| automation `magictodo_morning_due` | `automations/todo.yaml` | 09:30 daily: runs `script.magictodo_notify_due`. |
| automation `magictodo_notification_action` | `automations/todo.yaml` | On `mobile_app_notification_action` with action `MAGICTODO_DONE_<id>` or `MAGICTODO_SNOOZE_<id>` (other actions are ignored): calls `magictodo_done` / `magictodo_snooze`, then reruns the script with a headline, which replaces the notification in place: `Done: X. Next: Nov 30.` (the Next part only for a repeating task), `Snoozed: X. Back Tue Nov 10.`, or `Couldn't do that: <server error>`. With nothing left due, the title is `To-do: nothing due` and there are no buttons. |
| `rest_command.magictodo_reply` | `configuration.yaml` | `id:`, `text:` → `POST /api/tasks/{id}/reply` (the same queue as the app's reply box). |
| automation `magictodo_claude_notification_action` | `automations/todo.yaml` | Buttons on Claude's pushes (`dispatch.job_push`: tag `magictodo-job-<id>`, tap = the task's page, **Open** = same URL). `MAGICTODO_REPLY_<id>` (Reply on both "Claude needs you" and "Claude did" pushes, `behavior: textInput`, the text arrives as `reply_text`): calls `magictodo_reply`, then replaces the notification (same tag) with `Sent to Claude: <first 80 chars>` or `Couldn't send: <server error>` (`no task matches 'x'`, empty text, server down). `MAGICTODO_SEEN_<id>` (Read): calls `rest_command.magictodo_seen` (`id:` -> `POST /api/tasks/{id}/seen`: the newest finished run is marked seen, so the app's lime dot and Finished count clear on every device), then clears the notification (a refused call still clears it). |
| To-do dashboard | `dashboards/todo.yaml` (sidebar "To-do") | Markdown card of the due list from the `tasks` attribute, plus the two counts. |

No general dashboard exists (Overview is HA's auto-generated one; taking control of it would
freeze it), so the card got its own YAML dashboard, like the other dashboards there. The two sensors
also show up on the auto-generated Overview.

The ticket asked for `todo_say`/`todo_done`. The voice work had already made `magictodo_say`, so
the new command follows that prefix.

## Verified 2026-11-09

- Sensors read real values (0, then 2 with two `ZZ test` tasks, one 2 days overdue).
- `automation.trigger` with nothing due: the trace shows no branch taken, nothing sent. With the
  two test tasks: notification title `To-do: 2 due (1 overdue)`, message
  `• ZZ test HA overdue — 2d late` / `• ZZ test HA morning due`.
- `rest_command.magictodo_done` `{"id": "ps5t"}` → 200, task completed.
- `rest_command.magictodo_say` `"mark ZZ test HA morning due as done"` → 202, in `inbox.jsonl`
  with source `ha`. todo-nl ran `todo done x0xx` five seconds later. (2026-11-09; since 2026-11-12 the phrase is saved as a task as said.)
- The card's template rendered through `/api/template` with sample tasks. After an HA restart the
  `todo-dashboard` is listed and its config loads.

## Verified 2026-11-09 (notification buttons, MTD-2e1imp)

With three `ZZ test notif` tasks (one 8 days overdue, a 3-week repeat 7 days overdue, one due
today), traces read through the websocket `trace/get` API:

- `automation.trigger` on the morning automation: title `To-do: 3 due (2 overdue)`, `data.actions` a
  real list: `MAGICTODO_DONE_bdgq` "Done: ZZ test notif snooze me", `MAGICTODO_DONE_9e4d`
  "Done: ZZ test notif toilets", `MAGICTODO_SNOOZE_bdgq` "Not today: ZZ test notif sno…".
- `POST /api/events/mobile_app_notification_action {"action": "MAGICTODO_DONE_9e4d"}`: the repeating
  task's next due date became 2026-11-30, 3 weeks after the day it was done (the toilets case).
  Follow-up: `To-do: 2 due (1 overdue)` / `Done: ZZ test notif toilets. Next: Nov 30.` with the
  buttons rebuilt for what is left.
- `MAGICTODO_SNOOZE_bdgq`: hidden until 2026-11-10, due unchanged; `Not today: … Back Tue Nov 10.`
- Done on the last due task: `To-do: nothing due` / `Done: ZZ test notif plain chore.`, no buttons.
  `MAGICTODO_DONE_qqqq`: `Couldn't do that: no task matches 'qqqq'`. An unrelated action
  (`SOMETHING_ELSE`) did not run the script.
- Not verified: tapping a real button on the phone (asked on MTD-3rira1).

## Verified 2026-11-13 (Claude notification buttons, MTD-s28udt)

- Real haiku job `ZZ test notif buttons: answer needed`: handed back, so a real "Claude needs you: ..." push with Reply/Open went to the phone (`notify_error` None); the reply was fired by hand (`POST /api/events/mobile_app_notification_action {"action": "MAGICTODO_REPLY_r1a9", "reply_text": "..."}`), the activity shows the `message` step and a `Continuing with your reply` turn, and the run finished with a real "Claude did: ..." push (Read/Open). Trace: `rest_command.magictodo_reply` then `Sent to Claude: ZZ test: the word is banana...` with `tag` and `clickAction`.
- `MAGICTODO_REPLY_qqqq`: `Couldn't send: no task matches 'qqqq'`. Empty reply text: `Couldn't send: the reply was empty.` `MAGICTODO_SEEN_r1a9`: `clear_notification` for that tag.
- Watch: a ZZ test push with a Reply button was sent while the Pixel Watch was on adb, but it was **not mirrored** to the watch (`dumpsys notification` showed none after 30 s; the phone was not on adb, so it could not be locked, and Wear OS does not bridge pushes while the phone is in use). So whether Reply offers voice input on the watch is **not checked**; the watch was re-locked.
- Not verified: tapping the buttons on the real phone.

## Watch check, 2026-11-13 (MTD-l6eng5): blocked, the phone drops every HA push

- Both devices on adb, both locked first (`unlock.sh phone|watch --lock`). A real haiku job (`ZZ test watch reply`, archived afterwards) was handed back; `notify.mobile_app_pixel_8` was called by dispatch as usual.
- Nothing reached the watch **because nothing reached the phone**: `adb shell dumpsys notification` on the Pixel 8 lists `io.homeassistant.companion.android ... importance=NONE userSet=true` and its stats say `numEnqueuedByApp=92, numPostedByApp=0, numBlocked=92`. Android blocks the whole HA app's notifications, so no to-do push (morning list, "Claude needs you", "Claude did") has been shown on the phone, and none can mirror. The watch's own `dumpsys notification` had no `magictodo-job` entry; its screen was off (Dozing) and was not woken.
- Not changed (a phone setting). Ask Alex ticket MTD-h7fqs6: Settings > Apps > Home Assistant > Notifications > on. Then repeat this check; MTD-l6eng5 stays open until the watch screenshots (notification, Reply UI, typed reply landing as a `message` step) are looked at.
- This also means the 2026-11-13 "verified" lines above only prove HA accepted the push (`notify_error` None), not that it was displayed.
