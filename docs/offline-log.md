# Offline log

Alex, 2026-11-25: "all offline alerts in the app should get logged and then a job should analyze them once a day to see if it's a bug, with an 'analyze now' button on each as well (remove analyze now if i don't touch it for 1w)".

## What is logged (on the device)

`web2/src/data/offlinelog.ts`. Every time the app's Offline bar shows (`conn === "offline"`) one **spell** is
recorded in `localStorage` `mt2.offline-log` (newest 50): `id` (random), `started` (the first failed request
since the last good one, else when the bar showed), `ended` (set when back; `null` if the page went away),
the request that failed first (`method`, `path` without its query), `failure` (`network`, `timeout`,
`http 502`, `stream`), `via` (`fetch` or `sse`: the event stream), `online` (`navigator.onLine`),
`visibility`, `build`, `ua`. Every spell is logged, however short; the analyzer decides.
Back online, finished spells are POSTed to `/api/offline-events` and dropped once accepted (idempotent on
`id`). A spell still open when the page is hidden or closed is sent as it is (`ended: null`, `sendBeacon`);
the finished copy fills in `ended` later, and a spell left open by a page that is gone is uploaded as it is
on the next load. No device label exists in the app: the server records `metrics.device_of(user agent)`.

Not logged (MTD-gylepr, 2026-11-28): a fetch that times out after the page was hidden at any point during it
(`request()` in `web2/src/data/api.ts`). The browser throttles or freezes a background page, so the 52-133 s
"timeouts" seen with the server answering in under 5 s were the phone, not the network. The call still throws,
but no spell is recorded and the bar doesn't show; the visible kick refetches.

## Where it lands (server)

Table `offline_events` (store migration 26; `magictodo/offline.py`): `id device started ended duration_s detail
created verdict reason analyzed_at analyzing_at ticket touched_at`. `GET /api/offline-events` lists newest first
with `analyze_now` and `analyzing`; `POST /api/offline-events/{id}/analyze` starts the analysis in a thread and
answers at once; `todo offline` lists, `todo offline analyze [ID | --pending]` judges (CLI parity).

## How the verdict is made

For each event, evidence for [started - 2 min, ended + 2 min]: todo-server's journal
(`journalctl --user -u magic-todo.service`: stopped / started / errors, so a deploy restart shows),
the API requests the server logged in `metrics.db` (per device, with 5xx counts: other devices getting through
while this one failed points at the phone's network), and `tailscale status` (current state only, not history).
The requests evidence also has `latency` for everyone in the window (`offline.latency`, MTD-z2u09l): p50/p90/max
ms, how many took 10 s or more (the app gives up on GET /tasks at 10 s, others at 15 s), the five slowest, and
`longest_stall_s` (the longest stretch with a request in flight and none finishing). Without it, the evening of
2026-11-26 (requests taking 30-130 s while timing rebuilds fought over the GIL, fixed by MTD-pw99pi, MTD-7r1zgu
and MTD-tclcet) read as "server healthy, no 5xx" and the alerts were filed as desktop bugs.
A failed collector is recorded as an error and the analysis goes on. Then one `claude -p` (haiku, no tools,
`route.ask`, metrics kind `offline`; held by `quota.managed_hold()`) gets the events, the evidence and the
open "Offline alert:" tickets, and answers `{verdict: bug | not_bug | unclear, reason, title, same_as}` for each.
Rule of thumb in the prompt: no network, app in the background, or a blip during a deliberate restart is not a
bug; server up, device online, others reachable but this device failing, or the server erroring, hanging or too slow (p90 near 10 s, requests over 10 s, a 20 s+ stall: filed as server slowness, not a device bug) is.
A **bug** files one Pebble ticket in this project (`pb create --type bug --priority 3`, title "Offline alert: ...");
if an open "Offline alert:" ticket has the same cause (`same_as`), it gets a comment instead. A held or failed
run leaves the event un-analyzed (its `reason` says why) and the next run retries it.

## The daily job

`systemd/todo-offline.timer` (daily 06:30, `Persistent`) runs `todo-offline.service`:
`todo offline analyze --pending`. Pending = no verdict yet and either ended or started over an hour ago.
Events that started within 10 minutes of the previous one share one claude call. Install with
`systemd/install.sh`.

## The Analyze now button

Settings > Offline log (`web2/src/components/OfflineLog.tsx`) lists recent events: when, how long, device,
failure, verdict and reason (or "Not analyzed yet" / "Analyzing…"), the ticket id. Each row has **Analyze
now** while `analyze_now` is true: until 7 days after the later of the event's `created` and `touched_at`.
Tapping it sets `touched_at` (so it stays another 7 days) and re-analyzing an analyzed row is allowed. After
7 untouched days the button is gone (the daily job has judged the event anyway). Only the button touches a
row: expanding a row only shows its details (a deliberate simplification: no separate touch route).

## Counting Analyze-now taps

A tap is `POST /api/offline-events/{eid}/analyze`, and the server's `measure` middleware logs every request
in `metrics.db`'s `http` table with the route template. The daily job and `todo offline analyze` do not go
through the API, so this counts only taps (and kept for `prune_http`'s 90 days):

```
sqlite3 ~/.local/share/magic-todo/metrics.db "SELECT COUNT(*) AS taps, MIN(ts), MAX(ts) FROM http \
  WHERE method = 'POST' AND route = '/api/offline-events/{eid}/analyze' AND status = 200"
```

(Without the status filter it also counts refused ones, 404 for a bad id.) `todo metrics http --by route`
shows the same route with its request count. The app also logs a `tap offline-analyze-now` row in
`app_events` (`todo metrics app` lists taps too), counted per device. A re-check on 2026-12-02 decides whether to remove the
button if Alex never tapped it (CLAUDE.md: removing a feature needs an `Ask Alex:` ticket).
