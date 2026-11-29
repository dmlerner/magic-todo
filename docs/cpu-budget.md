# CPU and memory budget for Claude runs (todo hjhf, 2026-11-18)

## Why

On the evening of 2026-11-18 the desktop felt locked up: load average 28 to 38 on 12 cores, swap 6.7 of 8 G
full, and up to a dozen Claude sessions going at once. The work itself came from what the runs launch,
not from `claude` (each `claude -p` uses little CPU). Several runs were each running the full test suite
with `pytest -n 8` plus headless Chromium, and parallel-job shares meant up to three of those at once. Job
reh8 alone had run at Nice 0 for an hour (it started before todo 6dwr added Nice 10). The same overload
caused the app's Offline flicker (todo 6dwr).

Nice 10 (6dwr) only sets priority. It does nothing about memory or I/O, and it doesn't stop twelve
background processes from filling every core.

## What

1. **Shared slice.** `runner.start_unit` (Claude tasks, chats, backlog tickets, reviewer follow-ups) and
   `jobtrig.launch` (job runs) pass `--slice=todoruns.slice` (`runner.RUN_SLICE`). The slice
   (`systemd/todoruns.slice`, installed by `systemd/install.sh`) applies to all of them together:
   - `CPUQuota=800%`: at most 8 of the 12 cores, even when the machine is idle. 4 always stay free for
     the app server, Home Assistant, the desktop and Alex's own sessions.
   - `CPUWeight=20`, `IOWeight=20`: when the machine is busy, runs get a fifth of a normal unit's share.
     A probe with 12 busy loops on the loaded machine got about 3.5 cores and was never throttled. The
     weight, not the quota, is what usually holds runs back.
   - `MemoryHigh=12G`, `MemoryMax=16G`, `MemorySwapMax=3G`: the same reasoning as `~/.config/systemd/user/claude.slice`.
     A runaway is killed inside the slice instead of pushing the desktop through the 8 G swap file.
   - The name has no dash on purpose. systemd treats `todo-runs.slice` as a child of `todo.slice`, and
     its weight would then compete only with itself.
2. **Delegating the cpu controller (system change).** Ubuntu's `user@.service` delegates only the memory
   and pids controllers, so `CPUQuota`/`CPUWeight` on user units did nothing.
   `/etc/systemd/system/user@.service.d/delegate-cpu.conf` (`Delegate=cpu cpuset io memory pids`) was added
   with sudo, then `sudo systemctl daemon-reload` and `systemctl --user daemon-reexec`. Running units
   survived the re-exec. To undo: delete the file, run daemon-reload, and reboot or re-exec the user
   manager. `install.sh` prints the commands when delegation is missing.
3. **Test workers that fit the machine.** `pytest.ini` uses `-n auto`, and `tests/conftest.py`
   (`xdist_workers`) picks the count: 8 on an idle machine, otherwise the cores left free by the
   1-minute load, at most 4 inside a background run (Nice ≥ 10), never fewer than 2.
   `PYTEST_XDIST_AUTO_NUM_WORKERS=N` overrides it, and `-n 0` still works for `-x` or pdb.
4. **Runs already going at the time** (one-off, not in code): every live `todo-dispatch-run-*` unit was
   given `CPUWeight=20 CPUQuota=400% IOWeight=20` with `systemctl --user set-property --runtime`, and its
   Nice-0 processes were reniced to 10 (82 processes in reh8). These settings go away when the units end.

## Not done (on purpose)

- No limit on how many runs start at once beyond the dispatcher's existing `max_parallel` and the
  one-job-per-folder rule. Quota policy says no other caps (`docs/quota.md`), and with the slice an extra
  run slows the others down instead of slowing the desktop.
- Alex's own interactive sessions (`claude.slice`, his zsh `c()`) are not CPU-capped. That's his
  foreground work, outside this repo.
- The automation Chrome (Xvfb, under an old interactive session's scope) burns about 0.2 of a core all
  the time: 35 CPU-hours in 8 days in its GPU process. It isn't magic-todo's, so it was left alone and is
  noted here.

## Checking it

```
systemctl --user status todoruns.slice          # tasks, memory, CPU used, "high/max" shown
cat /sys/fs/cgroup/user.slice/user-1000.slice/user@1000.service/todoruns.slice/cpu.stat   # nr_throttled
systemd-cgtop --depth=3                         # per-slice CPU now that accounting is on
```
