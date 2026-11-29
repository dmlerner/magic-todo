"""Weekly quota pace, for Alex's information only  (MTD-t4swlh; display-only since todo 9f01)

Is the plan's weekly window being used faster than the week passes (used% > elapsed% + margin, the
reset not near)? Shown in the app (Jobs, Settings, the usage panel), `todo dispatch status` and
`todo quota`. Nothing decides on it: no launch waits for pace and the backlog neither holds nor
scales by it (Alex, 2026-11-18: no pausing or slowing except quota.py's hard rules: out of usage,
the 90% weekly reserve, runaway pauses). It was a brake (MTD-t4swlh), then a hint for the backlog
judge (todo cpbz), now display only (todo 9f01).

  used%     the real 7-day utilisation, `unifiedWindows.seven_day.utilization` as the usage monitor
            (claude-usage-bar, refreshed about hourly) writes it to ~/.cache/claude-usage-monitor/anchor.json
            (the same number the claude-quota-breakdown skill calibrates to). It is Claude Code's own
            figure for the plan, not an estimate; between refreshes it is up to an hour old.
  elapsed%  how far through the week we are, from the weekly reset: Wednesday 02:00
            America/Los_Angeles by default (dispatch.json: pace_reset_day / pace_reset_time / pace_tz).
  not ahead when the number is missing or older than `pace_stale_h`, when the anchor is for another
            week, when fewer than `pace_free_h` hours remain to the reset, or when used <= elapsed +
            `pace_margin_pts`. `pace_enabled: false` hides the pace line.

EXEMPT_TAG (`now`) lives here for history: quota.py uses it to exempt a task from the 90% reserve and
runaway pauses.
"""

from __future__ import annotations

import datetime as dt
import json
import os
from pathlib import Path
from zoneinfo import ZoneInfo

DEFAULTS = {
    "pace_enabled": True,
    "pace_margin_pts": 5.0,        # points ahead of the week's pace tolerated
    "pace_free_h": 12.0,           # inside this many hours before the reset: free
    "pace_stale_h": 3.0,           # a usage reading older than this is ignored (free)
    "pace_reset_day": "wed",
    "pace_reset_time": "02:00",
    "pace_tz": "America/Los_Angeles",
}
WEEK = dt.timedelta(days=7)
DAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
EXEMPT_TAG = "now"


def anchor_path() -> Path:
    return Path(os.environ.get("MAGICTODO_USAGE_ANCHOR", Path.home() / ".cache/claude-usage-monitor/anchor.json"))


def _cfg(cfg: dict | None) -> dict:
    if cfg is None:
        from .dispatch import config
        cfg = config()
    return {k: cfg.get(k, v) for k, v in DEFAULTS.items()}


def next_reset(now: dt.datetime, c: dict) -> dt.datetime:
    """The next weekly reset after `now` (aware, in the reset's zone)."""
    tz = ZoneInfo(c["pace_tz"])
    hh, mm = (int(x) for x in str(c["pace_reset_time"]).split(":"))
    local = now.astimezone(tz)
    cand = local.replace(hour=hh, minute=mm, second=0, microsecond=0)
    cand += dt.timedelta(days=(DAYS.index(str(c["pace_reset_day"]).lower()[:3]) - local.weekday()) % 7)
    while cand <= local:
        cand += dt.timedelta(days=7)
    return cand


def read_used(path: Path | None = None) -> tuple[float, dt.datetime, dt.datetime | None] | None:
    """(used %, when it was read, the reset it belongs to) from the usage monitor's anchor, or None."""
    try:
        a = json.loads((path or anchor_path()).read_text())
        w = a["windows"]["seven_day"]
        reset = w.get("reset")
        return (float(w["util"]), dt.datetime.fromtimestamp(float(a["anchor_time"]), dt.timezone.utc),
                dt.datetime.fromtimestamp(float(reset), dt.timezone.utc) if reset else None)
    except (OSError, ValueError, KeyError, TypeError):
        return None


def state(cfg: dict | None = None, now: dt.datetime | None = None, used: tuple | None = "read") -> dict:
    """{ahead, reason, used_pct, elapsed_pct, margin, resets, clears, source_age_min}. Never raises.
    `ahead`: used faster than the week passes; `clears`: when an even pace would catch up. Display only."""
    c = _cfg(cfg)
    now = (now or dt.datetime.now(dt.timezone.utc)).astimezone(dt.timezone.utc)
    reset = next_reset(now, c)
    elapsed = 100 * (1 - (reset - now) / WEEK)
    out = {"enabled": bool(c["pace_enabled"]), "ahead": False, "used_pct": None, "elapsed_pct": round(elapsed, 1),
           "margin_pts": c["pace_margin_pts"], "resets": reset.isoformat(timespec="minutes"), "clears": None,
           "reason": "", "source_age_min": None}
    if not c["pace_enabled"]:
        out["reason"] = "the pace line is off"
        return out
    if used == "read":
        used = read_used()
    if used is None:
        out["reason"] = "no usage reading"
        return out
    pct, at, her = used
    out["used_pct"] = round(pct, 1)
    out["source_age_min"] = round((now - at).total_seconds() / 60)
    if now - at > dt.timedelta(hours=float(c["pace_stale_h"])):
        out["reason"] = f"usage reading is {out['source_age_min']} min old"
        return out
    if her is not None and abs((her - reset).total_seconds()) > 3600:
        out["reason"] = "usage reading is for another week"
        return out
    if reset - now <= dt.timedelta(hours=float(c["pace_free_h"])):
        out["reason"] = f"reset within {c['pace_free_h']:g} h"
        return out
    ceiling = elapsed + float(c["pace_margin_pts"])
    if pct <= ceiling:
        # No percentages here: the app shows this under the usage meter, where a second "%" (week elapsed)
        # read as a rival projection (todo task syk2). Every % Alex sees is a share of the quota.
        out["reason"] = "on pace"
        return out
    # Clears when the week catches up (used% held), or at the free window before the reset, whichever is first.
    catch = reset - WEEK + WEEK * ((pct - float(c["pace_margin_pts"])) / 100)
    clears = min(catch, reset - dt.timedelta(hours=float(c["pace_free_h"])))
    out.update(ahead=True, clears=clears.isoformat(timespec="minutes"),
               reason=f"ahead of pace: {pct:.0f}% of the week's quota used, ahead of an even pace")
    return out
