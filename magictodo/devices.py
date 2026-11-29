"""Tasks that wait for Alex's Pixel Watch or Pixel 8 to be on adb (wireless debugging).

Tags `needs-watch` / `needs-phone` on a Claude task, or on any ancestor, hold it until that device
is listed by `adb devices -l`; the phone also only counts once Alex has left it alone for 2 minutes
(`phone-guard idle`, life/devtools/claude/phone-guard). Tests set MAGICTODO_ADB_DEVICES to fake `adb devices -l` output
(an empty value means adb lists nothing) and never start the connect script."""

from __future__ import annotations

import os
import subprocess
import time
from pathlib import Path

from .model import ancestors
from .nl import state_dir

# The watch is Alex's current one only (Pixel Watch 5 LTE large, since 2026-11-24): its serial, device name or
# fixed IP. "model:Pixel_Watch" also matched the old small watch (68141WRDQL709S, godric_lte), which sits on adb
# and started needs-watch jobs that then couldn't reach the real watch (todo 1tj9, 2026-11-26).
SIGNS = {"watch": ("66301WRDTL5081", "device:wisteria", "192.168.1.177:"),
         "phone": ("model:Pixel_8", "39151FDJH00E6S")}
TAGS = {"needs-watch": "watch", "needs-phone": "phone"}
CONNECT = Path.home() / ".claude/skills/connect-watch/connect.sh"
PHONE_GUARD = Path.home() / ".local/bin/phone-guard"
NUDGE_EVERY_S = 600


def parse(text: str) -> set[str]:
    out = set()
    for line in text.splitlines():
        parts = line.split()
        if len(parts) < 2 or parts[1] != "device":
            continue
        for dev, signs in SIGNS.items():
            if any(s in line for s in signs):
                out.add(dev)
    return out


def on_adb() -> set[str]:
    """The devices ("watch", "phone") currently on adb; empty when adb is missing or fails."""
    fake = os.environ.get("MAGICTODO_ADB_DEVICES")
    if fake is not None:
        return parse(fake)
    try:
        r = subprocess.run(["adb", "devices", "-l"], capture_output=True, text=True, timeout=5)
    except (OSError, subprocess.SubprocessError):
        return set()
    out = parse(r.stdout) if r.returncode == 0 else set()
    if "phone" in out and not phone_idle():
        out.discard("phone")
    return out


def phone_idle() -> bool:
    """Alex hasn't used the phone for 2 minutes (phone-guard). True when phone-guard isn't installed."""
    if not PHONE_GUARD.exists():
        return True
    try:
        return subprocess.run([str(PHONE_GUARD), "idle"], capture_output=True, timeout=20).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def needs(tasks: dict, tid: str) -> set[str]:
    """The devices a task waits on: its own needs-* tags and its ancestors'."""
    out = set()
    for t in [tasks[tid], *ancestors(tasks, tid)]:
        out |= {TAGS[g] for g in t.get("tags") or [] if g in TAGS}
    return out


def label(devs: set[str]) -> str:
    return "the " + " and ".join(d for d in ("phone", "watch") if d in devs)


def memo(fn=None):
    """A getter that asks adb once, and only when first called."""
    fn = fn or on_adb
    box: list = []

    def get() -> set[str]:
        if not box:
            box.append(fn())
        return box[0]
    return get


def nudge_watch() -> bool:
    """Start the connect script, detached, at most once per NUDGE_EVERY_S. Never under test."""
    if os.environ.get("MAGICTODO_ADB_DEVICES") is not None or not CONNECT.exists():
        return False
    stamp = state_dir() / "watch-nudge"
    try:
        if time.time() - stamp.stat().st_mtime < NUDGE_EVERY_S:
            return False
    except OSError:
        pass
    stamp.parent.mkdir(parents=True, exist_ok=True)
    stamp.touch()
    subprocess.Popen([str(CONNECT)], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                     stderr=subprocess.DEVNULL, start_new_session=True)
    return True
