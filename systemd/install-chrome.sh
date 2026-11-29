#!/usr/bin/env bash
# Install the automation-Chrome boot unit (MTD-613xwz). Safe to rerun; never touches a Chrome already running.
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
mkdir -p ~/.config/systemd/user
command cp -f "$here"/automation-chrome.service "$here"/automation-chrome.timer ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now automation-chrome.timer
systemctl --user list-timers automation-chrome.timer --no-pager
