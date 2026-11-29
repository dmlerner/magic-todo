#!/usr/bin/env bash
# Install/refresh the magic-todo user units and (re)start them. Safe to rerun, on this desktop or
# a fresh machine. The units run from %h/gdrive/life/personal/magic-todo (~/gdrive is the Insync
# Drive folder). What it can't do itself (tailscale serve, the Keep and Claude tokens, HA) is
# checked at the end and printed as a to-do; see docs/install.md "A fresh machine".
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
root="$(dirname "$here")"
mkdir -p ~/.config/systemd/user ~/.local/share/magic-todo

# The venv the bin/ scripts run in (always a venv; never system Python).
if [ ! -x "$root/venv/bin/python" ]; then
  python3 -m venv "$root/venv"
  "$root/venv/bin/pip" install -q -r "$root/requirements.txt"
fi

# User units run at boot without a login only with linger.
if [ "$(loginctl show-user "$USER" -p Linger --value 2>/dev/null)" != "yes" ]; then
  loginctl enable-linger "$USER" || echo "WARNING: run 'sudo loginctl enable-linger $USER', or nothing starts until you log in"
fi

command cp -f "$here"/magic-todo.service "$here"/todo-keep.service "$here"/todo-keep.timer \
  "$here"/todo-dispatch.service "$here"/todo-dispatch.timer "$here"/todo-dispatch.path \
  "$here"/todo-snapshot.service "$here"/todo-snapshot.timer "$here"/todo-backup.service "$here"/todo-backup.timer "$here"/todo-jobs.service "$here"/todo-jobs.timer "$here"/todo-jobscan.service "$here"/todo-jobscan.timer "$here"/todo-backlog.service "$here"/todo-backlog.timer "$here"/todo-offline.service "$here"/todo-offline.timer "$here"/todo-voice.service "$here"/todo-whisper.service "$here"/todo-timing-influx.service "$here"/todo-timing-influx.timer "$here"/todo-rotate.service "$here"/todo-rotate.timer "$here"/todo-calendar.service "$here"/todo-calendar.timer "$here"/todoruns.slice ~/.config/systemd/user/
# Retired 2026-11-12: todo-inbox ran Claude's tidy pass on captures, which Alex had removed.
for u in todo-inbox.path todo-inbox.timer todo-inbox.service; do
  if [ -e ~/.config/systemd/user/"$u" ]; then
    systemctl --user disable --now "$u" 2>/dev/null
    rm -f ~/.config/systemd/user/"$u"
  fi
done
systemctl --user daemon-reload
systemctl --user enable magic-todo.service todo-keep.timer todo-dispatch.timer todo-dispatch.path todo-snapshot.timer todo-backup.timer todo-jobs.timer todo-jobscan.timer todo-backlog.timer todo-offline.timer todo-voice.service todo-whisper.service todo-timing-influx.timer todo-rotate.timer todo-calendar.timer
systemctl --user restart magic-todo.service
systemctl --user restart todo-keep.timer todo-dispatch.timer todo-dispatch.path todo-snapshot.timer todo-backup.timer todo-jobs.timer todo-jobscan.timer todo-backlog.timer todo-offline.timer todo-voice.service todo-whisper.service todo-timing-influx.timer todo-rotate.timer todo-calendar.timer
systemctl --user --no-pager status magic-todo.service | head -5
systemctl --user --no-pager list-units 'todo-keep*' 'todo-dispatch*' 'todo-snapshot*' 'todo-jobs*' | head -14

# Things outside this script's reach: say what is missing.
[ -e ~/.config/magic-todo/influx.json ] || echo "TODO: ~/.config/magic-todo/influx.json (url, org, bucket magictodo, token) for todo-timing-influx (docs/timing.md, Dashboard)"
[ -e ~/gdrive/life/personal/magic-todo/bin/todo ] || echo "TODO: ~/gdrive must point at the Drive folder holding life/ (the units' paths use it)"
tailscale serve status 2>/dev/null | grep -q ':8445' || echo "TODO: sudo tailscale serve --bg --https=8445 http://127.0.0.1:8377   (docs/install.md)"
[ -s ~/.config/claude/oauth-token ] || echo "TODO: ~/.config/claude/oauth-token (claude setup-token) for todo-nl and todo-dispatch"
[ -s "$HOME/gdrive/life/devtools/keep/.master_token" ] || echo "TODO: the Keep master token (~/.claude/skills/google-keep/SKILL.md, Auth)"
# todoruns.slice's CPU cap needs the cpu controller delegated to user managers (Ubuntu: memory+pids only).
grep -qw cpu /sys/fs/cgroup/user.slice/user-$(id -u).slice/user@$(id -u).service/cgroup.controllers 2>/dev/null || echo "TODO: printf '[Service]\\nDelegate=cpu cpuset io memory pids\\n' | sudo tee /etc/systemd/system/user@.service.d/delegate-cpu.conf; sudo systemctl daemon-reload; systemctl --user daemon-reexec   (docs/cpu-budget.md)"
command -v claude >/dev/null || [ -x ~/.local/bin/claude ] || echo "TODO: install Claude Code (claude) for todo-nl and todo-dispatch"
